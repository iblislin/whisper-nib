import functools
import io
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel
from openai import OpenAI

from utils import ConfigManager


TEMPERATURE_FALLBACK_STEP = 0.2
TEMPERATURE_FALLBACK_MAX = 1.0


def temperature_ladder(base_temperature):
    """
    Build the ascending temperature sequence faster-whisper retries through.

    faster-whisper guards against repetition loops with compression_ratio_threshold
    and against silence-hallucination with log_prob_threshold, but both guards work
    by RETRYING the segment at a higher temperature. They therefore only do anything
    when `temperature` is a sequence. Upstream passes the scalar straight from the
    config, which silently disables the retry: the bad output is detected and then
    returned anyway. That is how a single utterance came back as the word 為了
    repeated several hundred times.

    Args:
        base_temperature (float): The configured starting temperature.

    Returns:
        tuple[float]: base_temperature and each fallback step up to the maximum.
    """
    ladder = []
    temperature = base_temperature
    while temperature <= TEMPERATURE_FALLBACK_MAX + 1e-9:
        ladder.append(round(temperature, 2))
        temperature += TEMPERATURE_FALLBACK_STEP
    return tuple(ladder) or (base_temperature,)


def convert_with_opencc(text, opencc_config):
    """
    Convert Chinese text between variants using the system OpenCC command line tool.

    Whisper emits Simplified Chinese for language='zh' regardless of the initial
    prompt, so a deterministic conversion pass is what actually guarantees
    Traditional output. The system binary is used instead of a Python binding
    because it carries the full, better-maintained OpenCC dictionaries; the
    subprocess costs a few milliseconds on dictation-length text.

    Args:
        text (str): The text to convert.
        opencc_config (str): An OpenCC config name such as 's2twp' or 's2tw'.

    Returns:
        str: The converted text, or the original text if conversion is unavailable
             or fails. Conversion is cosmetic, so it must never lose a transcription.
    """
    if not shutil.which('opencc'):
        # Windows has no system OpenCC; the PyPI `opencc` wheel bundles the same
        # dictionaries (verified: s2twp gives 软件数据网络默认接口 -> 軟體資料網路預設介面).
        try:
            import opencc
            return opencc.OpenCC(opencc_config).convert(text)
        except Exception as e:
            ConfigManager.console_print(
                f"opencc_config is '{opencc_config}' but neither the opencc binary nor "
                f'the opencc Python package is usable ({e}); leaving the transcription unconverted.'
            )
            return text

    try:
        result = subprocess.run(
            ['opencc', '-c', opencc_config],
            input=text,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (subprocess.SubprocessError, OSError) as e:
        ConfigManager.console_print(f'OpenCC conversion failed ({e}); using the raw transcription.')
        return text

    return result.stdout.strip()

def create_local_model():
    """
    Create a local model using the faster-whisper library.
    """
    ConfigManager.console_print('Creating local model...')
    local_model_options = ConfigManager.get_config_section('model_options')['local']
    compute_type = local_model_options['compute_type']
    model_path = local_model_options.get('model_path')

    if compute_type == 'int8':
        device = 'cpu'
        ConfigManager.console_print('Using int8 quantization, forcing CPU usage.')
    else:
        device = local_model_options['device']

    try:
        if model_path:
            ConfigManager.console_print(f'Loading model from: {model_path}')
            model = WhisperModel(model_path,
                                 device=device,
                                 compute_type=compute_type,
                                 download_root=None)  # Prevent automatic download
        else:
            model = WhisperModel(local_model_options['model'],
                                 device=device,
                                 compute_type=compute_type)
    except Exception as e:
        ConfigManager.console_print(f'Error initializing WhisperModel: {e}')
        ConfigManager.console_print('Falling back to CPU.')
        model = WhisperModel(model_path or local_model_options['model'],
                             device='cpu',
                             compute_type=compute_type,
                             download_root=None if model_path else None)

    ConfigManager.console_print('Local model created.')
    return model

def transcribe_local(audio_data, local_model=None):
    """
    Transcribe an audio file using a local model.
    """
    if not local_model:
        local_model = create_local_model()
    model_options = ConfigManager.get_config_section('model_options')

    # Convert int16 to float32
    audio_data_float = audio_data.astype(np.float32) / 32768.0

    # hotwords rides in the same <|startofprev|> region as initial_prompt, but it is
    # passed per 30s window rather than accumulated: it survives both a prompt reset
    # from the temperature ladder and the [-223:] eviction that drops initial_prompt
    # once a long dictation has produced more than half a context of its own text.
    response = local_model.transcribe(audio=audio_data_float,
                                      language=model_options['common']['language'],
                                      initial_prompt=model_options['common']['initial_prompt'],
                                      hotwords=model_options['common'].get('hotwords'),
                                      condition_on_previous_text=model_options['local']['condition_on_previous_text'],
                                      temperature=temperature_ladder(model_options['common']['temperature']),
                                      vad_filter=model_options['local']['vad_filter'],
                                      # faster-whisper decodes each timestamp-delimited
                                      # segment separately; see config_schema.yaml.
                                      without_timestamps=bool(model_options['local'].get('without_timestamps')),)
    return ''.join([segment.text for segment in list(response[0])])

def transcribe_api(audio_data):
    """
    Transcribe an audio file using the OpenAI API.
    """
    model_options = ConfigManager.get_config_section('model_options')
    # The SDK defaults to a 600 s timeout, so a request caught in a stalled ssh tunnel
    # just hangs (15-40 s measured on the Windows install). A short timeout hands it to
    # the SDK's own retry, which resends over the tunnel the watchdog has restarted by
    # then. Resending is safe: a transcription has no side effects on the server.
    client = OpenAI(
        api_key=os.getenv('OPENAI_API_KEY') or None,
        base_url=model_options['api']['base_url'] or 'https://api.openai.com/v1',
        timeout=15.0,
        max_retries=3,
    )

    # Convert numpy array to WAV file
    byte_io = io.BytesIO()
    sample_rate = ConfigManager.get_config_section('recording_options').get('sample_rate') or 16000
    sf.write(byte_io, audio_data, sample_rate, format='wav')
    byte_io.seek(0)

    # OpenAI's audio API has no hotwords, VAD or temperature-ladder fields, so these
    # travel as extra form fields. The self-hosted whisper-server reads them to decode
    # exactly as local mode does (transcribe_local above); the real OpenAI endpoint
    # would ignore or reject them, so they are only sent to a non-OpenAI base_url.
    extra_body = None
    base_url = model_options['api']['base_url'] or ''
    if base_url and 'api.openai.com' not in base_url:
        ladder = temperature_ladder(model_options['common']['temperature'])
        extra_body = {
            'vad_filter': 'true' if model_options['local']['vad_filter'] else 'false',
            'condition_on_previous_text':
                'true' if model_options['local']['condition_on_previous_text'] else 'false',
            'temperature_fallback': ','.join(str(t) for t in ladder),
        }
        if model_options['common'].get('hotwords'):
            extra_body['hotwords'] = model_options['common']['hotwords']

    response = client.audio.transcriptions.create(
        model=model_options['api']['model'],
        file=('audio.wav', byte_io, 'audio/wav'),
        language=model_options['common']['language'],
        prompt=model_options['common']['initial_prompt'],
        temperature=model_options['common']['temperature'],
        extra_body=extra_body,
    )
    return response.text

def apply_replacements(text, spec):
    """Rewrite words the model reliably mis-hears, per a 'wrong=>right, ...' spec.

    hotwords biases the decoder towards a term but cannot guarantee it: "Docker"
    sat in the hotword list and still came out as "Darker" and as 達克. Where the
    wrong form is stable and has been seen in the log, a deterministic pass is what
    actually fixes it — the same reasoning as the OpenCC conversion above.

    ASCII patterns are matched as whole words, and matching is case-sensitive on
    purpose: the risk here is a rule firing on text that was never wrong, and the
    mis-heard form arrives capitalised as a proper noun ("Darker") while the genuine
    English word arrives lowercase ("a darker shade"). The cost is that a lowercase
    mis-hearing goes unrepaired, which is the safer direction to fail in. CJK
    patterns have no word boundaries to anchor to and are matched literally.

    Every substitution is printed so that a false positive shows up in the log
    instead of silently editing the user's words.

    Args:
        text (str): The transcription.
        spec (str): Comma-separated 'wrong=>right' pairs, or None.

    Returns:
        str: The rewritten text, unchanged if the spec is empty or malformed.
    """
    if not spec:
        return text

    for pair in spec.split(','):
        if '=>' not in pair:
            ConfigManager.console_print(f"ignoring malformed replacement {pair.strip()!r}")
            continue
        wrong, right = (part.strip() for part in pair.split('=>', 1))
        if not wrong:
            continue
        # Not \b: in Python a Han character is a word character, so \b found no
        # boundary in "tiki要先" and the rule silently missed (2026-10-08). The word
        # edge that matters is against another Latin letter or digit only.
        pattern = (rf'(?<![A-Za-z0-9_]){re.escape(wrong)}(?![A-Za-z0-9_])'
                   if wrong.isascii() else re.escape(wrong))
        text, count = re.subn(pattern, right, text)
        if count:
            ConfigManager.console_print(f"replaced {wrong!r} -> {right!r} x{count}")
    return text


@functools.lru_cache(maxsize=256)
def _simplified_form(word):
    """The Simplified spelling of a kept word, i.e. what Whisper usually emits for it."""
    return convert_with_opencc(word, 't2s')


def convert_keeping(text, opencc_config, keep_spec):
    """Run OpenCC, but leave the comma-separated words in `keep_spec` untouched.

    s2twp's phrase table maps 文件 to 檔案 and 參數 to 引數, which is right for
    Mainland or CS-textbook usage and wrong for this user. Repairing it afterwards
    is impossible: once 文件 and 檔案 have both become 檔案 they cannot be told
    apart. So each kept word is swapped for a private-use placeholder before the
    conversion and restored after it; placeholders pass through OpenCC unchanged
    (verified for the CLI and the PyPI package).

    Words are listed in Traditional. Whisper may emit either script (参数 or 參數,
    and s2twp rewrites both), so the word and its Simplified form are both
    shielded, and either one is restored as the Traditional word as written.
    """
    words = [w.strip() for w in (keep_spec or '').split(',') if w.strip()]
    variants = {}
    for i, word in enumerate(words):
        for form in {word, _simplified_form(word)}:
            variants.setdefault(form, i)
    for form in sorted(variants, key=len, reverse=True):
        text = text.replace(form, chr(0xE000 + variants[form]))
    text = convert_with_opencc(text, opencc_config)
    for i, word in enumerate(words):
        text = text.replace(chr(0xE000 + i), word)
    return text


# Marks that a fine-tuned model was measured repeating ("，，", "：：", "！！"). Ellipses are
# deliberately absent: "……" and "..." are correct as written and must survive.
_COLLAPSIBLE_PUNCT = '，。：；！？、,:;!?'
_PUNCT_RUN = re.compile(f'[{re.escape(_COLLAPSIBLE_PUNCT)}]{{2,}}')


def collapse_punctuation(text):
    """
    Reduce every run of two or more adjacent punctuation marks to a single mark.

    breeze-turbo-r3 degenerates into doubled marks (53 of 300 formosaspeech outputs even
    without a prompt, 2026-10-01), which neither CER nor a punctuation rate can see. The
    marks always arrive glued together, so a deterministic pass removes them completely.
    A run of identical marks keeps one of them; a mixed run such as "：！" keeps the LAST,
    because that is the one ending the clause. Applied after every other text pass.

    Args:
        text (str): The transcription.

    Returns:
        str: The text with each punctuation run collapsed to one mark.
    """
    return drop_unmatched_close_paren(_PUNCT_RUN.sub(lambda m: m.group(0)[-1], text))


def drop_unmatched_close_paren(text):
    """
    Remove each full-width "）" that has no "（" open before it.

    The same doubling hits brackets ("））" with only one "（", seen twice in one
    afternoon, 2026-10-07). Collapsing "））" outright would break real nesting such as
    "（a（b））", so only a closer with nothing left to close is dropped. An opener that
    is never closed is kept: where it should end cannot be known.
    """
    depth = 0
    out = []
    for ch in text:
        if ch == '（':
            depth += 1
        elif ch == '）':
            if depth == 0:
                continue
            depth -= 1
        out.append(ch)
    return ''.join(out)


def exclamation_to_period(text):
    """
    Replace exclamation marks with full stops.

    The same model writes "！" at 1.6-3.6x the rate of the reference transcripts, often
    where the speaker's tone did not call for it. Off by default: real exclamations exist,
    so this trades them away for a calmer default, and only the user can make that call.
    """
    return text.replace('！', '。').replace('!', '.')


_HAN = '㐀-䶿一-鿿豈-﫿'
_HAN_THEN_LATIN = re.compile(f'([{_HAN}])([A-Za-z0-9])')
_LATIN_THEN_HAN = re.compile(f'([A-Za-z0-9])([{_HAN}])')
_FULLWIDTH_PUNCT = '，。、；：？！（）「」『』【】〈〉《》…'
_SPACE_BEFORE_FULLWIDTH = re.compile(f' +([{_FULLWIDTH_PUNCT}])')
_SPACE_AFTER_FULLWIDTH = re.compile(f'([{_FULLWIDTH_PUNCT}]) +')


def cjk_latin_spacing(text):
    """
    Put one space between a Han character and an adjacent Latin letter or digit.

    The model is inconsistent here: on this user's log about half of all Han/letter
    boundaries came out unspaced (2026-10-07), while their own writing always spaces
    them, digits included (第 3 輪). Full-width punctuation is not Han, so "，IP"
    stays as it is.

    The user's writing rule (2026-10-07): full-width punctuation is never spaced on
    either side, so any space the model left there ("IP ，") is removed as well.
    """
    text = _HAN_THEN_LATIN.sub(r'\1 \2', text)
    text = _LATIN_THEN_HAN.sub(r'\1 \2', text)
    text = _SPACE_BEFORE_FULLWIDTH.sub(r'\1', text)
    return _SPACE_AFTER_FULLWIDTH.sub(r'\1', text)


def post_process_transcription(transcription):
    """
    Apply post-processing to the transcription.
    """
    # Whisper's tokenizer is byte-level: when the model emits only some bytes of a
    # multi-byte character, decoding yields U+FFFD. The character is unrecoverable,
    # so drop it. 81 of 4,027 logged lines carried one (2026-10-22), nearly all
    # inside degenerate punctuation runs that collapse_punctuation then tidies.
    transcription = transcription.replace('�', '').strip()
    post_processing = ConfigManager.get_config_section('post_processing')

    # Run the variant conversion first so the checks below see the final text.
    opencc_config = post_processing.get('opencc_config', 'off')
    if opencc_config and opencc_config != 'off':
        transcription = convert_keeping(transcription, opencc_config, post_processing.get('opencc_keep'))

    transcription = apply_replacements(transcription, post_processing.get('replacements'))

    # Exclamation first, collapse last: "！。" must become "。", not "。。".
    if post_processing.get('exclamation_to_period'):
        transcription = exclamation_to_period(transcription)
    if post_processing.get('collapse_punctuation'):
        transcription = collapse_punctuation(transcription)
    if post_processing.get('cjk_latin_spacing'):
        transcription = cjk_latin_spacing(transcription)

    if post_processing['remove_trailing_period'] and transcription.endswith('.'):
        transcription = transcription[:-1]
    if post_processing['add_trailing_space']:
        transcription += ' '
    if post_processing['remove_capitalization']:
        transcription = transcription.lower()

    return transcription

RECORDINGS_DIR = 'recordings'


def save_recording(audio_data, keep):
    """Write the recording as a timestamped WAV and prune all but the newest `keep`."""
    os.makedirs(RECORDINGS_DIR, exist_ok=True)
    sample_rate = ConfigManager.get_config_section('recording_options').get('sample_rate') or 16000
    name = datetime.now().strftime('%Y%m%d-%H%M%S-%f')[:-3] + '.wav'
    sf.write(os.path.join(RECORDINGS_DIR, name), audio_data, sample_rate)
    wavs = sorted(f for f in os.listdir(RECORDINGS_DIR) if f.endswith('.wav'))
    for old in wavs[:-keep]:
        os.remove(os.path.join(RECORDINGS_DIR, old))
    return name


def log_recording(name, seconds, text):
    """Append one line per transcription so a recording can be matched to how long it took."""
    # newline='\n': text mode on Windows would write \r\n, and the \r ended up in labels.
    with open(os.path.join(RECORDINGS_DIR, 'index.tsv'), 'a', encoding='utf-8', newline='\n') as f:
        f.write(f"{name}\t{seconds:.2f}\t{text.replace(chr(9), ' ').replace(chr(10), ' ')}\n")


def transcribe(audio_data, local_model=None):
    """
    Transcribe audio date using the OpenAI API or a local model, depending on config.
    """
    if audio_data is None:
        return ''

    keep = ConfigManager.get_config_value('misc', 'save_recordings') or 0
    name = None
    if keep > 0:
        # Diagnostic only: a failed save must never cost the user the transcription.
        try:
            name = save_recording(audio_data, keep)
        except OSError as e:
            ConfigManager.console_print(f'could not save the recording ({e}); transcribing anyway.')
    started = time.monotonic()

    if ConfigManager.get_config_value('model_options', 'use_api'):
        transcription = transcribe_api(audio_data)
    else:
        transcription = transcribe_local(audio_data, local_model)

    result = post_process_transcription(transcription)
    if name:
        try:
            log_recording(name, time.monotonic() - started, result)
        except OSError as e:
            ConfigManager.console_print(f'could not update recordings/index.tsv ({e}).')
    return result

