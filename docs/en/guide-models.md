<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Models and the API mode

A model is the file that turns speech into text. It runs on your computer.
In the [API mode](#api-mode), a server does this work.

The settings are in Settings › Model options. "Recognition" switches between "Local model" and "API".

## Our models

The model is called whisper-turbo-zhtw. It is Whisper large-v3-turbo, trained further for Taiwanese Mandarin.

We recommend the round r7.1. It comes in three files:

| File | Size | For whom |
|---|---|---|
| q8_0 | About 874 MB | Computers with a discrete graphics card. Choose it if you are not sure |
| q6_k | About 680 MB | Computers without one. It is faster on the processor |
| f16 | About 1.6 GB | Cards with much memory. It needs about 0.7 GB more |

We compared f16 and q8_0 with the older model r3.2, on 295 dictations of the author.
The character error rates were 4.49% and 5.01%.

### Another choice: r8.1

r8.1 is for people with a word list of their own: names, products, terms. It makes better use of the list.

That is also its weakness. When a listed word sounds like the word you said, it may write the listed one.
Without a word list, or for the live preview while you speak, use r7.1.

The model cards have all numbers, the training data and the licences. They are in Chinese. The cards of r8.1, r7.1, r6 and r4 also have a summary in English:
[r7.1](../models/whisper-turbo-zhtw-r7.1.md), [r8.1](../models/whisper-turbo-zhtw-r8.1.md), [r6](../models/whisper-turbo-zhtw-r6.md), [r4](../models/whisper-turbo-zhtw-r4.md), [r3.2](../models/whisper-turbo-zhtw-r3.2.md).

## Download or change a model

1. Find the list "Available models".
2. Press "Download" in a row. The blue button is the recommended file.
3. When the download is done, press the check mark in that row (Use this model).
4. Press "Apply".

- r8.1 is below "Another choice". It appears after the program has read its release, which needs the network.
- Older rounds are below "Older". You can still use them.
- The program checks each file against the checksum of its release.
- The red trash button deletes a model.

When a newer round comes out, the program tells you once.
**It does not change your model.** A download does not change it either.

With no "Model path" set, the program chooses a file itself and remembers it.

- It chooses another one only when that file is gone.
- After you download the recommended model, the list asks whether to use it. Press the check mark to switch.

When you have not used an older round for 30 days, a line on the Status page and in the list says so.
It also counts unfinished downloads that are 30 days old.

- **Delete** frees the space. You can download the model again from the list.
- **Keep** leaves the files. The program does not ask about them again.

The program never deletes a model by itself.

To use a ggml model of your own, press "Browse" at "Model path", choose the file, and press "Apply".
It is not enough to put the file in the models folder: the program goes on with the model that it has.
The "Automatic" button goes back to the program's own choice.

### Stock models of OpenAI

The list does not have them. Our models are trained for Taiwanese Mandarin.

1. Download a ggml file from the [model collection](https://huggingface.co/ggerganov/whisper.cpp) of whisper.cpp.
2. In Settings › Model options, press "Browse" at "Model path" and choose the file.
3. Press "Apply".

- A stock model has no live preview.
- It may write Simplified characters. Set "OpenCC config" on the "Post processing" page to `s2tw` to get Traditional ones. Installed versions have this set.

## Settings of the local model

- **Language**: choose 「中文（zh）」 for Chinese. Whisper has no separate choice for Traditional Chinese.
- **Auto-detect**: the model finds the language of each recording. Without a graphics card, short recordings then take almost twice as long.
- **Device**: "GPU" is the graphics card. Choose "CPU" if the card makes problems.

On a computer with integrated graphics, the CPU is sometimes faster. If you often wait 3 seconds or more, the program measures this once while you do not use it. If the CPU is faster, it tells you and asks on the "Status" page whether to change.

You seldom need these:

| Setting | What it does |
|---|---|
| Flash attention | Makes the graphics card faster. `auto` turns it off on Intel graphics |
| Threads | Empty means automatic |
| VAD filter | Cuts the parts where nobody speaks, so the model invents no text there |
| Suppress NST | Stops descriptions of sounds in the text |

The engine is whisper.cpp. It keeps the model in memory.

Did you use faster-whisper in an installation from source? See [how to change](../whispercpp-backend.md#從-faster-whisper-換過來) (in Chinese).

## Where the models come from

The base model, Whisper large-v3-turbo, has the MIT licence. Our models have their own licence, see the model cards.

We trained r7.1 on real speech only. The background noise comes from public-domain, CC0 and CC BY recordings.
`ATTRIBUTION.txt` in the release of the model lists the authors.

The model r3.2 was called breeze-turbo r3.2. Files with the old name still work.
Its training data had speech that MediaTek's BreezyVoice made.

**It is not MediaTek's Breeze-ASR-25 and does not come from it.** We have no connection with MediaTek.

We used Breeze-ASR-25 only for comparison.

## API mode

In this mode **your recordings go to the server**, for example OpenAI or a server of your own.

![The settings of the API mode](../images/en-api.png)

The address in the picture is an example.

1. Open Settings › Model options.
2. Choose "API" in "Recognition".
3. Fill in "Base URL". Leave it empty for OpenAI.
4. Choose a "Model", or type the name that your server expects.
5. Type the "API key". Leave it empty if your server needs none.
6. Press "Apply".

The settings of the local model stay, so you can switch back at any time.

Some servers have a sign-in. Press "Sign in" below "Account" and finish in the browser. The program then stores the key itself.

### Where the key is

| System | Place |
|---|---|
| Windows | Windows Credential Manager |
| Linux | Secret Service, the keyring of the system |
| Neither of them | A file that only your account can read |

- The key is never in the configuration file. The program does not show it again.
- Each server has its own key.
- The program sends the environment variable `OPENAI_API_KEY` only to OpenAI. There it goes before a stored key.

Your own server also gets the dictionary words that are told to the model. OpenAI does not get them, because its API has no field for them.

The server also gets the "Initial prompt", and so does OpenAI. In the mode "Continuous", it can also get the text of the segments before. If a server says that it does not use these texts, it does not get them.

### Set up your own server

The program includes a skill, a set of instructions for a coding agent. The agent sets up the server for you.

First find the buttons:

1. Open Settings › Model options.
2. Choose "API" in "Recognition".
3. The buttons are at "Base URL".

The page "Correction" also has a button "Install for Claude Code". That one is for training a model.

With Claude Code:

1. Press "Install for Claude Code".
2. Start a new Claude Code session.
3. Ask it to "set up a WhisperNib server for me".

With another coding agent:

1. Press "Download the server setup skill". This needs no network.
2. Unzip it, and put `whisper-server-setup` in the skills folder of your agent.
3. Ask the agent to "set up a WhisperNib server for me".

At the end, the skill writes `whispernib-connection.json`. Press "Import connection" and choose this file to fill in "Base URL".
The file [contains no key](../server-connection-file.md).

To set up a server by hand, see the [Compose guide](../../deploy/compose/README.md).

### Use a whisper-server in a container

The local model uses only a `whisper-server` that WhisperNib starts itself. Use the API mode for one in a container:

1. Start the container yourself, with the options below.
2. Open Settings › Model options.
3. Choose "API" in "Recognition".
4. Type `http://127.0.0.1:8080/v1` in "Base URL".
5. Type `whisper-1` in "Model".
6. Press "Apply".

```bash
docker run -d -p 127.0.0.1:8080:8080 <your image and volumes> \
    whisper-server -m <model file> --host 0.0.0.0 --port 8080 \
    --inference-path /v1/audio/transcriptions
```

- With `-p 127.0.0.1:8080:8080`, only this computer reaches it. `whisper-server` has no key.
- If you use another port, change the address too.
- The API mode has no live preview.

### Update or remove a skill

After the installation, the same button shows the version.

- When there is a newer one, the button says "Update skill".
- The red trash button removes the skill. It does not change a running server, its settings or its keys.
- If you changed files of the skill, the program lists them. It keeps your copy in `~/.claude/whispernib-skill-backups/`.
