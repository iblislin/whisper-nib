# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#303: the conversion into the characters of Taiwan leaves Traditional text alone
(src/whispernib/taiwan_script.py, called by postprocess.convert_keeping; the rules are in
docs/rewrite-specs/transcription.md 5.3.1).

Real OpenCC, in this process. Skipped without the package.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_taiwan_script
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import re
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import opencc_tables  # noqa: E402
from whispernib import postprocess, taiwan_script  # noqa: E402
from whispernib.preview_text import PreviewText  # noqa: E402

try:
    import opencc
except ImportError:
    opencc = None

BOTH = ('s2tw', 's2twp')


@unittest.skipIf(opencc is None, 'the opencc package is not installed')
class Case(unittest.TestCase):
    def setUp(self):
        package = mock.patch.object(postprocess, 'opencc_uses_package', return_value=True)
        package.start()
        self.addCleanup(package.stop)

    def convert(self, text, config='s2tw', keep=None):
        return postprocess.convert_keeping(text, config, keep)

    def assertConverts(self, pairs, configs=BOTH):
        for config in configs:
            for text, expected in pairs:
                with self.subTest(text, config=config):
                    self.assertEqual(self.convert(text, config), expected)

    def assertStays(self, texts, configs=BOTH):
        self.assertConverts([(text, text) for text in texts], configs)


class TraditionalTextStays(Case):
    def test_names_that_look_simplified_to_opencc(self):
        self.assertStays(['請找里長', '鄰里長者', '萬里長城', '去峇里島玩', '岳飛', '游先生', '游錫堃', '丑時',
                          '余先生說', '范小姐來', '皇后來了', '于先生說'])

    def test_plain_opencc_does_change_them(self):
        # the control: without this, the test above says nothing
        for text in ('請找里長', '岳飛', '游先生', '丑時'):
            with self.subTest(text):
                self.assertNotEqual(postprocess.convert_with_opencc(text, 's2tw'), text)

    def test_what_was_right_stays_right(self):
        self.assertStays(['走了三公里', '三里路', '后里', '岳父', '只有三個', '水準', '干涉'])

    def test_opencc_is_not_asked(self):
        with mock.patch.object(postprocess, 'convert_with_opencc') as asked:
            self.assertStays(['請找里長', '后里'])
        asked.assert_not_called()

    def test_the_variants_of_taiwan(self):
        self.assertConverts([('裏面', '裡面'), ('祕密', '秘密'), ('一羣人', '一群人'),
                             ('林國樑過橋樑', '林國樑過橋梁'), ('\uf9e4來', '理來')])

    def test_the_words_of_taiwan_with_s2twp_only(self):
        pairs = [('軟件與內存', '軟體與記憶體'), ('打開文件', '開啟檔案'), ('里長的軟件', '里長的軟體'),
                 ('岳飛用鼠標', '岳飛用滑鼠'), ('游先生的硬盤', '游先生的硬碟'), ('丑時看視頻', '丑時看影片')]
        self.assertConverts(pairs, ['s2twp'])
        self.assertStays([text for text, _ in pairs], ['s2tw'])


class CommonCharactersOpenccChanges(Case):
    """Every common character of Taiwan (Big5 level 1) that plain s2tw changes when it stands alone,
    63 with OpenCC 1.4.2. Beside Traditional text each belongs to one of three groups."""

    # Taiwan writes them, as surnames or in these words: they stay.
    STAY = {
        '丑': '丑時 小丑', '丰': '丰采 張三丰', '于': '于小姐', '云': '云云 云小姐', '仆': '前仆後繼',
        '伙': '伙食 傢伙', '余': '余小姐', '佣': '佣金', '准': '不准 批准', '几': '茶几', '凶': '凶手 吉凶',
        '划': '划船', '占': '占卜 占領', '吁': '長吁短嘆', '后': '皇后 后里', '咨': '咨文', '咸': '咸豐 咸小姐',
        '夸': '夸父', '尸': '尸位素餐', '岩': '岩石', '岳': '岳父 岳飛 岳小姐', '帘': '窗帘', '干': '干涉 若干 干小姐',
        '征': '征服 長征', '斗': '北斗 斗六', '朴': '朴子 朴小姐', '杠': '抬杠', '杰': '周杰倫', '涌': '涌泉',
        '游': '游泳 上游 游小姐', '筑': '筑前煮 筑小姐', '腌': '腌肉', '范': '范老師 范小姐', '辟': '復辟',
        '郁': '濃郁 郁小姐', '采': '風采 采小姐', '里': '里長 公里 鄰里', '雇': '雇用', '霉': '發霉', '虱': '虱目魚',
        '肴': '佳肴', '苧': '苧麻', '晒': '晒衣服'}
    # Another form of the same character: OpenCC's last step for Taiwan (TWVariants) decides, and 台.
    VARIANTS = {'喫': '吃', '檐': '簷', '污': '汙', '泄': '洩', '樑': '梁', '癡': '痴', '祕': '秘', '纔': '才',
                '脣': '唇', '台': '臺'}
    # Taiwan does not write them, whatever stands around them.
    SIMPLIFIED = {'么': '麼', '儿': '兒', '听': '聽', '坏': '壞', '并': '並', '扑': '撲', '愿': '願', '挂': '掛',
                  '荐': '薦', '虫': '蟲'}

    def test_the_groups_are_all_of_them(self):
        # a later OpenCC that changes one more must be looked at: put it into its group
        common = [chr(code) for code in range(0x4E00, 0xA000)
                  if opencc_tables.is_common_in_taiwan(chr(code))]
        self.assertGreater(len(common), 5000)
        changed = {ch for ch in common if postprocess.convert_with_opencc(ch, 's2tw') != ch}
        self.assertEqual(changed, {*self.STAY, *self.VARIANTS, *self.SIMPLIFIED})
        self.assertEqual(len(changed), len(self.STAY) + len(self.VARIANTS) + len(self.SIMPLIFIED))

    def test_the_first_group_stays_alone_and_in_its_words(self):
        for ch, words in self.STAY.items():
            for word in [ch, *words.split()]:
                self.assertIn(ch, word)
                self.assertStays([f'說{word}'])

    def test_the_others_are_converted(self):
        for ch, form in {**self.VARIANTS, **self.SIMPLIFIED}.items():
            self.assertConverts([(ch, form), (f'說{ch}', f'說{form}')])


class WordsOfTaiwanMakeNoNonsense(Case):
    """#567: text that is Taiwanese already, in which s2twp's words stand across the border of a word, or are a part
    of another word or name. All sentences are invented."""

    ACROSS_A_BORDER = [
        '會議在線上舉行', '請站在線外', '屋裡存在線索', '邊境的士兵很冷', '這讓球隊的士氣大振', '電視頻道很多', '部分區域會停電',
        '他是不分區立委', '這可以推導出結果', '記者報導出來了', '我幫忙搬運行李', '捷運行經這一站', '資料彙集成冊', '一群人聚集成群',
        '她畫的人像素描很美', '生意更加蓬勃', '警方跟進制裁', '房間內存在風險', '院內核酸檢驗', '數位圖書館開幕', '這是預算法案', '用運算子連起來',
        '這是真實例子', '到了果實時節', '人類型態很多', '他對象棋著迷', '聲音頻率太低', '業界面臨挑戰', '士兵穿著重裝甲', '由五個數組成',
        '球隊列為種子', '文字符號看不懂', '社交互動不多', '這臺空調用電不多', '避免提到他', '他相信道理', '這是針對新手的指針對照',
        '版權限制很多', '看印刷新聞稿', '這是歌詞組成的畫', '他重編程式', '許多任務還沒做', '注意安全角度', '公文檔案不見了', '這會提高致死機率',
        '這裡嚴禁用火', '向註冊機關申請', '影像素材不夠', '才華洋溢出眾', '他想改進程式', '鐵路總線上有車', '兩隊銜接口號', '寫一封簡短信函',
        '他帶回調查報告', '這明顯存在問題', '這網關係很大', '他們互相稱呼出現問題', '體積壓縮進去', '他模仿真實的聲音', '工人裝卸載具',
        '文字段落太長', '寫一支連線程式', '太陽光驅動馬達', '逃脫機會不大', '十字節拍', '把球拋出去', '攻打印度', '他立刻錄取了', '看資料來源文件',
        '分散列車班次', '用操作數據說話', '編碼率太低', '用秘密鑰匙開門', '強調度假的好處', '這會刺激活動力', '庫存盤點', '用手機上網卡住了',
        '老師的許多態度', '他踩著詭異步伐', '看全盤片段', '戴眼鏡像老師', '電影精彩超過預期', '這是確保存款安全', '公司來函數份', '她的歌聲明亮',
        '啟發心智能力', '大家各自行車', '他堅信號召', '他差點擊敗對手', '這會改變量子狀態', '請遵循環保法規', '看不懂這段程序言',
        '他檢查看看', '墾丁當地居民', '大家增加納稅', '他請她倚賴希望', '請把文件夾在書裡', '他輸出統計數據報告', '這是最高級別',
        '註冊表單在哪裡', '出租車輛很新', '這是狀態欄位']
    ONE_WORD = [
        '國家安全局', '統籌全局', '這家店包羅萬象', '萬象更新', '駿馬在草原上奔馳', '一輛奔馳的賽車', '不含食品添加物', '家裡的數據機壞了',
        '她讀高級中學', '他去社區大學上課', '依行政程序法辦理', '警方拿到搜索票', '丘比特的箭', '他們去喀布爾', '他住在溫布爾登',
        '道格拉斯先生', '他腦梗塞住院', '他向博客來買書', '高端疫苗', '這是智能障礙者的權益', '他的態度兼容並蓄', '例子不勝枚舉',
        '天上有捲積雲', '畫一張透視圖', '趙公元帥', '西歐拉丁文化']

    def test_a_word_across_a_border_stays(self):
        nonsense = {'用操作數據說話': '用操作資料說話', '他輸出統計數據報告': '他輸出統計資料報告'}    # a word in it is exchanged
        self.assertConverts([(text, nonsense.get(text, text)) for text in self.ACROSS_A_BORDER], ['s2twp'])

    def test_a_part_of_another_word_or_name_stays(self):
        self.assertStays(self.ONE_WORD, ['s2twp'])

    def test_where_it_is_that_word_it_is_exchanged_as_before(self):
        self.assertConverts([
            ('他一直在線', '他一直線上'), ('叫一輛的士', '叫一輛計程車'), ('把視頻傳給我', '把影片傳給我'), ('磁碟的分區', '磁碟的分割槽'),
            ('程式的性能', '程式的效能'), ('導出資料', '匯出資料'), ('他開奔馳汽車', '他開賓士汽車'), ('買奔馳', '買賓士'),
            ('飛往萬象', '飛往永珍'), ('全局變量', '全域性變數'), ('這是布爾代數', '這是布林代數'), ('內存不夠', '記憶體不夠'),
            ('數據太多', '資料太多'), ('直接連接電腦', '直接連線電腦'), ('用戶名稱', '使用者名稱'), ('在線下載', '線上下載')], ['s2twp'])

    def test_a_good_word_for_another_good_word_is_not_our_matter(self):
        # way 3 of #567 repairs nonsense only
        self.assertConverts([('選民的支持', '選民的支援'), ('重要消息', '重要訊息'), ('研究對象', '研究物件')], ['s2twp'])

    def test_other_characters_of_a_kept_phrase_get_their_form_of_taiwan(self):
        self.assertConverts([('用祕密鑰匙開門', '用秘密鑰匙開門')], ['s2twp'])

    def test_a_simplified_text_is_what_opencc_makes_of_it(self):
        for text in ('会议在线上举行', '边境的士兵很冷', '请把软件和视频发给我', '他在草原上奔驰', '这个用户的内存不够', '新年万象更新',
                     '电视频道很多', '打开文件看看数据', '这个项目的对象是学生', '国家安全局说明', '他们支持这个项目', '我们去里面看软件'):
            for config in BOTH:
                with self.subTest(text, config=config):
                    self.assertEqual(self.convert(text, config), postprocess.convert_with_opencc(text, config))

    def test_s2tw_does_not_ask_the_list(self):
        for word, form in taiwan_script._TABLES['taiwan_kept'].items():
            self.assertNotIn(word, taiwan_script._taiwan_step('s2tw')[1].get(word[:2], ()), form)
        self.assertStays(['會議在線上舉行', '他一直在線', '用戶名稱', '全局變量'], ['s2tw'])

    def test_a_long_text_is_quick(self):
        # 40,000 characters take about 10 ms; a search that goes back over the text would take minutes
        text = ('不在的電視頻道部分區域內存在線索，' * 2400)[:40000]
        started = time.monotonic()
        converted = self.convert(text, 's2twp')
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(converted, text)


class SimplifiedTextIsConverted(Case):
    SENTENCES = ['后天我们去里面看软件', '头发很干净', '请大家到楼下的面馆吃面', '一只猫和两只狗', '台风来了',
                 '这里有几个人', '你在做什么', '一种方法', '你确定', '一万元']

    def test_a_simplified_text_is_what_opencc_makes_of_it(self):
        for config in BOTH:
            for text in self.SENTENCES:
                with self.subTest(text, config=config):
                    self.assertEqual(self.convert(text, config),
                                     postprocess.convert_with_opencc(text, config))

    def test_the_ambiguous_characters_of_a_simplified_sentence(self):
        self.assertConverts([('后天我们去里面', '後天我們去裡面'), ('头发很干净', '頭髮很乾淨')])

    def test_a_sentence_without_evidence_beside_one_with_it(self):
        self.assertConverts([('我们走吧。三天后再来', '我們走吧。三天後再來'), ('在哪里？我们不知道', '在哪裡？我們不知道')])

    def test_the_other_directions_are_left_to_opencc(self):
        for config in ('tw2s', 'tw2sp', 's2t', 's2hk', 't2s'):
            for text in ('請找里長用軟體', '台灣的里長', '后天去'):
                with self.subTest(text, config=config):
                    self.assertEqual(self.convert(text, config),
                                     postprocess.convert_with_opencc(text, config))


class TextThatShowsNoScript(Case):
    """No character of one script only: words that cannot be Traditional are the evidence."""

    def test_such_words_are_converted(self):
        self.assertConverts([
            ('后天去里面看看', '後天去裡面看看'), ('在哪里', '在哪裡'), ('三天后', '三天後'), ('里面', '裡面'), ('后面有人', '後面有人'),
            ('先不要去那里', '先不要去那裡'), ('一加一等于二。', '一加一等於二。'), ('于是走了', '於是走了'), ('干杯', '乾杯')])

    def test_a_character_that_only_its_place_shows(self):
        self.assertConverts([('推理要在晚餐后', '推理要在晚餐後'), ('重建后的小林村', '重建後的小林村'),
                             ('晚餐后，去看大海', '晚餐後，去看大海'), ('于台北高等行政法院', '於臺北高等行政法院'),
                             ('中丰公路', '中豐公路'), ('南回公路', '南迴公路')])
        self.assertStays(['金曲歌后', '一代影后', '北宋皇后的故事', '甲后', '丰采', '丰姿', '張三丰', '回音', '于小姐'])

    def test_only_their_places_are_converted(self):
        self.assertConverts([('岳小姐在里面', '岳小姐在裡面'), ('游小姐三天后去后里', '游小姐三天後去后里'),
                             ('后天去峇里', '後天去峇里')])

    def test_right_traditional_text_without_evidence_stays(self):
        self.assertStays(['明天去后里', '住在后里', '水里玉山段','山里隧道', '金包里大路', '甲后路', '皇后', '公里', '每公里面', '余光中', '于美人', '范文芳',
                          '岳父', '了解', '人口分布', '周末', '只有三人', '若干人', '張三丰'])

    def test_a_traditional_character_makes_such_words_stay(self):
        self.assertStays(['鄰里面對大眾', '答案卷上寫著', '這里面'])

    def test_a_kept_traditional_word_is_evidence_too(self):
        self.assertEqual(self.convert('說明了里面', 's2tw'), '說明了里面')
        self.assertEqual(self.convert('權限在鄰里面前', 's2tw', ['權限', '鄰']), '權限在鄰里面前')

    def test_the_words_of_taiwan_come_after_them(self):
        self.assertConverts([('在后台打包', '在後臺打包')], ['s2tw'])
        self.assertConverts([('后天的文件', '後天的檔案')], ['s2twp'])


class MixedText(Case):
    def test_one_simplified_word_does_not_bring_the_harm_back(self):
        self.assertConverts([
            ('我們請里長來開會，還有一个問題', '我們請里長來開會，還有一個問題'),
            ('岳飛是宋朝的將領，没有人不知道', '岳飛是宋朝的將領，沒有人不知道'),
            ('游先生說他會來，这很好', '游先生說他會來，這很好')])

    def test_a_simplified_sentence_between_traditional_ones_is_converted_whole(self):
        self.assertConverts([
            ('請找里長。后天我们去里面。游先生來了', '請找里長。後天我們去裡面。游先生來了'),
            ('岳飛來了。头发很干净。里長說好', '岳飛來了。頭髮很乾淨。里長說好'),
            ('丑時還沒睡。两只猫在这里。余先生說好', '丑時還沒睡。兩隻貓在這裡。余先生說好')])

    def test_at_the_same_distance_simplified_wins_in_the_clause(self):
        self.assertConverts([('他們后来走了', '他們後來走了')])

    def test_the_words_of_taiwan_come_after_it(self):
        self.assertConverts([('里長的软件，請安裝', '里長的軟體，請安裝')], ['s2twp'])

    def test_a_character_taiwan_writes_too_is_no_evidence_beside_traditional(self):
        self.assertStays(['三灣南庄的里長', '虱目魚粥', '苧麻織的衣服', '美味佳肴與發霉的麵'])
        self.assertConverts([('一座小村庄', '一座小村莊')])


class Tai(Case):
    def test_it_is_written_in_full(self):
        self.assertConverts([('台灣', '臺灣'), ('台中', '臺中'), ('這台電腦', '這臺電腦'), ('平台', '平臺'),
                             ('这台电脑', '這臺電腦'), ('我们在台中', '我們在臺中')], ['s2tw'])

    def test_where_it_is_right_by_itself(self):
        self.assertStays(['天台山', '天台宗', '郭台銘', '台積電', '龍應台', '控制台', '仙台', '台州'])
        self.assertConverts([('郭台铭说', '郭台銘說'), ('台积电', '台積電')])

    def test_the_dictionary_of_the_ministry_writes_these_in_full(self):
        self.assertConverts([('兄台貴姓', '兄臺貴姓'), ('請台端說明', '請臺端說明'), ('王先生台啟', '王先生臺啟'),
                             ('王先生台鑒', '王先生臺鑒')])

    def test_what_only_looks_like_it(self):
        self.assertConverts([('神仙台灣見', '神仙臺灣見'), ('今天台灣下雨', '今天臺灣下雨'),
                             ('平台積極處理', '平臺積極處理')], ['s2tw'])

    def test_the_one_switch_leaves_it_as_written(self):
        with mock.patch.object(taiwan_script, 'TAI_IN_FULL', False):
            self.assertStays(['台灣', '臺灣', '這台電腦', '郭台銘'], ['s2tw'])
            self.assertConverts([('我们在台湾', '我們在台灣'), ('台风来了', '颱風來了'),
                                 ('我們在台灣。这台电脑', '我們在台灣。這台電腦')])
            self.assertConverts([('台式機', '桌上型電腦')], ['s2twp'])

    def test_the_youngest(self):
        self.assertStays(['家裡的老么'])
        self.assertConverts([('你在做什么', '你在做什麼')])


class KeepLists(Case):
    def test_the_users_words(self):
        self.assertEqual(self.convert('台中的文件和軟件', 's2twp', ['台中', '文件']), '台中的文件和軟體')
        self.assertEqual(self.convert('权限在这里', 's2twp', ['權限']), '權限在這裡')

    def test_a_kept_simplified_word_still_says_what_the_text_is(self):
        # 晚餐后 is no word of the table, so only 权 can say it
        self.assertEqual(self.convert('晚餐后权限', 's2tw', ['權限']), '晚餐後權限')

    def test_traditional_text_does_not_need_the_builtin_words(self):
        with mock.patch.object(postprocess, '_A_BUILTIN_FORM', re.compile('(?!)')):
            for word, _simplified in postprocess.OPENCC_BUILTIN_KEEP:
                self.assertStays([f'這是{word}'], ['s2tw'])
                if word != '聲明了':        # 聲明 is 宣告 in s2twp's words, which is no error of script
                    self.assertStays([f'這是{word}'], ['s2twp'])

    def test_the_builtin_words_in_both_scripts(self):
        self.assertConverts([('是只有三個', '是只有三個'), ('说明了三天后', '說明了三天後'), ('聲明了', '聲明了')])


class Tables(Case):
    def setUp(self):
        super().setUp()
        with open(taiwan_script.TABLES_FILE, encoding='utf-8') as f:
            self.tables = json.load(f)

    def test_the_file_is_what_the_installed_opencc_gives(self):
        try:
            built = opencc_tables.build()
        except OSError as error:        # a package without its command line programs
            self.skipTest(f'opencc_dict does not run here: {error}')
        self.assertEqual(self.tables, built, 'run tools/opencc_tables.py')

    def test_the_sets_agree_with_the_converters(self):
        simplified = ''.join(sorted(taiwan_script.SIMPLIFIED))
        traditional = ''.join(sorted(taiwan_script.TRADITIONAL))
        self.assertGreater(len(simplified), 2000)
        self.assertGreater(len(traditional), 2000)
        self.assertFalse(taiwan_script.SIMPLIFIED & taiwan_script.TRADITIONAL)
        to_taiwan = postprocess._opencc_converter('s2tw').convert
        to_simplified = postprocess._opencc_converter('t2s').convert
        self.assertEqual([ch for ch in simplified if to_taiwan(ch) == ch], [])
        self.assertEqual([ch for ch in traditional if to_simplified(ch) == ch], [])

    def test_characters_of_both_scripts_are_in_neither_set(self):
        for ch in '里后干只台岳游丑余范于面谷松准采云床峰群秘著乾':
            with self.subTest(ch):
                self.assertNotIn(ch, taiwan_script.SIMPLIFIED | taiwan_script.TRADITIONAL)

    def test_the_last_step_is_opencc_s_own(self):
        # every entry, alone: Traditional text gets from here what plain OpenCC would give, but for the four
        # words that are mostly another one in Taiwan (#567)
        kept = self.tables['taiwan_kept']
        self.assertEqual({entry for entry in self.tables['taiwan_phrases'] if entry in kept},
                         {'奔馳', '萬象', '全局', '布爾'})
        for config, names in (('s2twp', ('taiwan_phrases', 'taiwan_variant_phrases', 'taiwan_variants')),):
            for name in names:
                for entry, form in self.tables[name].items():
                    if entry in kept:
                        continue
                    with self.subTest(entry):
                        self.assertEqual(
                            taiwan_script._replace(entry, taiwan_script._taiwan_step(config)), form)

    def test_the_packages_ship_the_files(self):
        def read(*parts):
            with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
                return f.read()
        self.assertIn("'opencc_tables.json'", read('packaging', 'windows', 'whisperwriter.spec'))
        gateway = os.path.join('deploy', 'images', 'gateway')
        for name in ('taiwan_script.py', 'opencc_tables.json'):
            self.assertIn(f'src/whispernib/{name}', read(gateway, 'Dockerfile'))
            self.assertIn(f'!src/whispernib/{name}',
                          read(gateway, 'Dockerfile.dockerignore').splitlines())


class Preview(Case):
    def test_an_ambiguous_character_waits_until_the_text_shows_its_script(self):
        # 后 stands more than four characters before the first character that says Simplified, and
        # 吃完后 is no word of the table
        preview = PreviewText(lambda: {'opencc_config': 's2tw'})
        settled = [preview.update(committed, '')[0]
                   for committed in ('吃完后', '吃完后，大家一起', '吃完后，大家一起去看书，好不好')]
        self.assertEqual(settled[:2], ['', '吃完'])
        self.assertTrue(settled[2].startswith('吃完後，大家一起去看書'), settled)

    def test_it_waits_for_so_many_characters_at_most(self):
        preview = PreviewText(lambda: {'opencc_config': 's2tw'})
        text = '吃完后，' + '大家一起去玩好不好' * 3
        shown = [(preview.update(text[:n], '') or (None,))[0] for n in range(3, len(text) + 1)]
        waited = next(n for n, settled in enumerate(shown) if settled and '後' in settled)
        self.assertEqual(waited, taiwan_script.WAIT)

    def test_traditional_text_does_not_wait(self):
        preview = PreviewText(lambda: {'opencc_config': 's2tw'})
        self.assertEqual(preview.update('請里長說明一下這件事', '')[0], '請里長說明一')


if __name__ == '__main__':
    unittest.main()
