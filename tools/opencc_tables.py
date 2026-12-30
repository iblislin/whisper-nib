#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Write src/whispernib/opencc_tables.json: what postprocess.py needs from OpenCC's own tables to
leave Traditional text alone (#303).

    tools/opencc_tables.py            write the file from the installed opencc package
    tools/opencc_tables.py --check    say whether the file is up to date (exit code 1 if not)

Run it after an upgrade of the opencc package, with the Python that has it. The dictionaries are
binary (.ocd2); the package's own `opencc_dict` program turns them into text. The file holds

- simplified_only: characters of STCharacters whose Traditional forms do not include the character
  itself, without those that Taiwan writes that way (床, 峰, 群: OpenCC's standard form is another).
  To OpenCC 万, 种, 确 and 厂 are Traditional too, as rare characters of their own (万俟). They count
  as Simplified here: OpenCC's first form is another, and they are not among the common characters
  of Taiwan (level 1 of Big5, which Python's codec knows; NOT_TAIWANESE has four exceptions);
- traditional_only: characters of TSCharacters whose Simplified forms do not include the
  character itself, without those of simplified_only;
- both: the other characters of STCharacters with several Traditional forms, one of them the
  character itself (里, 后, 只): they say nothing about the script, and the conversion may change
  them;
- words: phrases of STPhrases made of characters that say nothing about the script, whose Traditional
  form is another one (里面: 裡面). They are the only evidence in a text without a character of one
  script only. The same table has the phrases that keep their form where they overlap such a word
  (公里), because the longest phrase wins, as in OpenCC. See _changed() for what is left out;
- taiwan_phrases, taiwan_variant_phrases, taiwan_variants: the last step of OpenCC's s2twp, which
  exchanges words (TWPhrases) and characters (TWVariantsPhrases, TWVariants) for Taiwan. Only the
  first form of each entry, which is the one OpenCC writes;
- taiwan_kept: the only table that is ours (#567). Phrases in which a word of taiwan_phrases is not that
  word, and what they are in Taiwan, mostly themselves (在線上, 的士兵, 包羅萬象). Made from the lists BORDERS,
  WHOLE, MOSTLY_ANOTHER and LONGER below. To repair another one, add it there and run this program.

The sets of one script leave out the rare characters above U+FFFF: with them, Python's `re` cannot
turn the set into its fast table, and one search in 2,000 characters takes 880 us instead of 4.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(REPO, 'src', 'whispernib', 'opencc_tables.json')


# Common characters by Big5 that Taiwan writes otherwise all the same: 願, 薦, 蟲, 掛.
NOT_TAIWANESE = '愿荐虫挂'
# Characters that Taiwan writes in these words too (了解, 宣布, 占有, 周末, 念書, 娘家, 吧台), and what OpenCC
# would make of them. Such a word does not show that a text is Simplified.
ALSO_TAIWANESE = {
    '了': '瞭', '布': '佈', '占': '佔', '周': '週', '念': '唸', '娘': '孃', '托': '託', '伙': '夥',
    '岩': '巖', '酸': '痠', '彩': '綵', '杯': '盃', '扎': '紮', '升': '昇', '欲': '慾', '凶': '兇', '巨': '鉅',
    '克': '剋', '奸': '姦', '幸': '倖', '戚': '慼', '弦': '絃', '咽': '嚥', '挨': '捱', '哄': '鬨', '暗': '闇',
    '污': '汙', '泄': '洩', '局': '侷', '恤': '卹', '昆': '崑', '愈': '癒', '拐': '柺', '雇': '僱', '背': '揹',
    '扣': '釦', '表': '錶', '家': '傢', '具': '俱', '溪': '谿', '沾': '霑', '合': '閤', '朱': '硃', '蒙': '濛矇懞',
    '修': '脩', '曲': '麴', '席': '蓆', '搜': '蒐', '向': '曏', '台': '檯臺', '出': '齣', '凌': '淩', '夫': '伕',
    '胡': '衚', '同': '衕',
}
# Right as they are: places (水里, 甲后路, and 后里 after a word that would take its 后), what is a surname
# with the beginning of a name as often as a word (余光, 于美人; OpenCC itself keeps 余光中 and many other
# whole names), and the words with 回 that Taiwan does not write with 迴.
KEPT = frozenset((
    '水里', '山里', '里里', '甲后路', '去后里', '在后里', '往后里', '向后里',
    '于家', '于心', '于征', '于杰', '于民', '于美', '于美人', '余光', '余子', '余威', '余安', '余思', '余映',
    '余明', '余江', '余波', '余珍', '余霞', '余音', '余香', '岳云', '范文', '范金',
    '回音', '回流', '回天', '回心', '回文', '回向'))

# The words of s2twp must not make nonsense of text that is Taiwanese already (#567). OpenCC looks for the longest
# word at each place and knows no border between words: 在|線上 holds 在線, 的|士兵 holds 的士. Each line has one of
# its words in brackets, and what stands before or after it when the letters are NOT that word. A line makes a phrase of
# the word and each neighbour, which stays as it is, because the longest phrase wins. Found in public text with the
# dictionary's word cutting, then read one by one.
BORDERS = '''
[的士] 兵 氣 族 官 大夫 人 林 卒 子 紳 農 師 用
不 部 得 劃 積 處 身 細 評 等 加 滿 充 水 [分區] 間 域 隔 別
[在線] 上 下 外 內 前 後 邊 旁 性 路 段 條 圈 粒 蟲 索 纜 材 頭 香 民 報 裝 軸 狀 型
電 衛 中 華 臺 影 收 無 歧 [視頻] 道 率 譜 段 繁
推 引 誘 報 教 執 主 制 領 指 倡 開 疏 訓 輔 宣 編 勸 傳 嚮 誤 [導出] 生 身
引 指 領 誘 疏 輔 教 報 主 [導入]
客 貨 捷 營 海 陸 裝 販 社 航 厄 幸 禁 偷 集 [運行] 李 業 銷 動 駛 經
聚 匯 彙 收 結 召 採 募 密 搜 編 劇 影 蒐 徵 選 文 詩 群 雅 總 凝 續 邀 招 [集成] 為 功 員 立 長 果 績 冊 書 團 群
女 男 雌 雄 彈 屬 特 理 線 毒 惰 異 磁 塑 母 神 [性能] 夠 力 源 否 量 幹
計 運 換 推 估 打 預 精 [算子]
預 運 計 推 心 珠 換 決 估 划 [算法] 定 案 院 人 官 令
普 溝 融 共 流 交 [通信] 徒 眾 仰 件 箱 函 念 任 賴 義 號
數 單 方 相 座 諸 車 攤 地 穴 部 水 職 電 層 點 櫃 展 定 進 學 首 [位圖] 書 案 靈 鑑 形
俯 仰 透 剖 側 正 前 後 平 三 主 頂 左 右 上 下 電 影 檢 監 重 審 [視圖] 書 片 像 案
[內存] 在 放 活 貨 款 續 有 留 取 摺 檔 疑 亡 入 身 儲
[內核] 酸 心 電 能 彈 廢 災 准 定 發 銷 武 子 查 物 糖
丘 邱 霍 芭 [比特] 別 定 利 殊 朗 斯 首 急 犬 納 設 種 寫 赦 區 性 徵 洛
厚 注 著 多 配 超 荷 側 負 貴 沉 [重裝] 甲 備 步 飾 置 騎 載 填 部隊 上陣
[類型] 態 號
[對象] 牙 徵 限 棋 山
影 聲 語 泛 噪 話 低 調 抖 [音頻] 道 率 譜 段 寬 帶 繁 頻
世 外 各 業 學 政 商 教 交 邊 境 視 租 天 [界面] 臨 對 積 前 貌 容 世
其 現 確 真 果 事 落 史 證 誠 老 厚 充 屬 [實時] 間 代 期 刻 機 段 常 裝 候 光 程 局
真 寫 現 [實模式]
真 現 其 如 [實例] 子 如 外
地 製 構 藍 版 插 企 試 路線 [圖標] 示 記 明 註 題 誌 準 籤 定
結 當 郵 警 總 各 佈 布 格 書 分 [局部] 分 長 署 隊 門
獨 首 開 [創建] 立 築 材
首 [批量] 產
試 企 意 [圖像]
打 十 [字體] 系 驗 育 型 制 力
提 [高清] 晰 水 河 潔 廉 楚 理 酒 白 新 醒 澈
來 開 資 [源碼] 頭
代 分 整 常 少 多 變 序 指 人 [數組] 成 合 織 員 隊 裝 件 長
印 盜 [刷新] 聞 鮮 臺幣
名 動 副 單 代 助 介 主 量 數 容 繫 複合 [詞組] 成 合 織
球 車 船 衛 領 軍 部 儀 主 聯 團 分 樂 戰 艦 縱 排 國家 游擊 [隊列] 為 入 席 出 車 隊
西 東 南 北 [歐拉] 丁 票
[字符] 號 合
[代碼] 頭
多 次 紀 歐 [元音] 樂 響 效 訊
[用戶] 外 口
社 外 知 建 [交互] 惠
空 強 烹 抽 協 聲 語 低 微 色 變 步 民 論 [調用] 途 詞 來 字 具 意
重 改 修 [編程] 式 序
避 罷 難 以 不 任 [免提] 及 供 前 早 出 案 議 到 高 交 醒 取
堅 加 牢 [固件]
增 施 參 追 [加載] 客 貨 荷 具 重 彈
相 崇 篤 深 迷 堅 聽 回 寫 [信道] 教 德 理 士 歉 別
手 [指針] 對
版 授 股 產 人 主 路 選舉 擁有 繼承 著作 [權限] 制 期 度 定 額
[納米] 爾 奇 克 夫 勒 特
揭 告 引 自 批 [發送] 醫 葬
強 協 小 大 曲 色 步 藍 空 [調製] 作 造 片 冷
幽 沉 [默認] 證 同
安 壘 攻 毆 [打開] 心 始 發 埠
皮 頻 履 肩 腰 [帶寬] 度 闊 鬆 廣
連 反 客 [串行] 動 為 程
[命令行] 事 動 為 政 使 走 進
螢 熒 反 燈 發 閃 感 觀 [光標] 準 示 記 誌 籤 度
許 眾 很 更 諸 太 過 最 [多任務]
安 完 成 周 [全角] 色 度 逐 落
公 滿 葡 法 天 [文檔] 案 名 次
調 檢 審 徹 搜 理 [查找]
假 殺 送 致 吊 猝 [死機] 會 率 構 制 器 械 庫 關 場
違 封 嚴 查 不 失 [禁用] 火
[註冊機] 構 關 械 制 會 動
影 人 圖 肖 成 映 [像素] 描 材 養 質 麵 未
橫 洋 滿 充 四 漫 [溢出] 來 去 色
[進程] 度 序 式
[總線] 上 下 路 索
銜 交 直 間 [接口] 服 譯 水 頭 令 號
簡 [短信] 息 函 仰
帶 撤 收 返 退 來 傳 取 [回調] 查 換 整 解 升 控
明 彰 [顯存] 在 有
官 全 [網關] 係 閉 於 注 門 連
稱 招 歡 [呼出] 來 去 口 現 身 缺 戰
壓 收 退 伸 濃 [縮進] 去 來 口 行 入 度
更 愈 [加蓬] 勃 鬆 萊
[圖庫] 姆 倫 爾
模 [仿真] 實 正
裝 [卸載]
文 十 [字段] 落
光 直 路 上 航 引 連 離 [線程] 度 式 序
陽 目 日 月 用 [光驅] 動 逐 離 除 使
逃 解 擺 [脫機] 會 關 構 能 體 制 車
單 文 十 [字節] 錄 目 奏 省 選 制
[拋出] 來 去 場
攻 敲 [打印] 度 第 尼
[菜單] 價 獨 元 一
[哈希] 爾 臘
立 即 時 此 片 一 [刻錄] 取 音 影 製
來 資 能 法 [源文件]
分 疏 解 離 [散列] 車
千 萬 單 多 位 [元數據]
編 解 誤 密 [碼率]
秘 祕 [密鑰] 匙
協 低 單 強 音 色 步 [調度] 過 日 假
刺 感 [激活]
刊 [登錄] 製 影 取
[鏈表] 示 現 面 達
放 [寬帶] 來 動 領 刺
[聲卡] 通 車
[花屏] 風
負 尊 嚴 承 [重載] 客 貨
[頁腳] 本
此 之 [外鍵] 盤 入
[主板] 塊
庫 [存盤] 點 查
上 官 [網卡] 住
許 [多態] 度 樣
傳 快 [遞歸] 還 屬
詭 怪 差 [異步] 伐 調
全 鍵 棋 算 [盤片] 段 刻
眼 遠 射 [鏡像]
精 色 [彩超] 過 越 級 人 速
空 強 對 [調試] 車 驗 鏡 圖
懸 [掛斷] 裂
確 擔 勞 健 環 酒 [保存] 款 放 摺
公 來 信 致 [函數] 份
歌 笑 叫 掌 原 相 呼叫 [聲明] 顯 亮 星 快 朗
心 理 才 機 [智能] 夠 力
各 獨 擅 [自行車] 輛
堅 微 愛立 相 深 [信號] 召 碼 角
差 弱 據 地 優 時間 [點擊] 敗 潰 中 沉 墜 落 倒 退 毀 殺
跟 引 累 打 改 推 促 激 先 增 [進制] 裁 止 定 度 勝 造 作 服 訂 伏
改 形 突 質 可 現 [變量] 子 產
開 [設備] 援 忘
[項目] 標 錄 睹
大 [連接] 受 觸 獲 掌 替 待
遵 依 [循環] 保
[程序] 幕 號 言 曲
反 放 播 [映射]
境 國 室 區 [內置] 物 身 辦 業
員 此 意 例 另 額 海 野 [外置] 身 業 放 入 於
無 極 末 兩 [端口] 頭 氣
勞 [支持] 續
[社區] 域
巡 調 檢 搜 探 理 [查看] 看 守 見 好 診
墾 布 拉 普 馬 但 壯 [丁當]
依 信 倚 仰 [賴希] 斯 臘 望
增 參 添 施 追 更 [加納] 入 悶 稅 粹 涼 尼亞 什
鬱金 [香農] 莊 場 夫 會
他 她 它 再 [也門] 當 前 門 可羅
阿 羅 克 維 馬 普 卡 塔 格 巴 沙 法 西 費 烏 赫 [拉莫] 斯 內 爾 尼 特 迪
克 米 維 烏 卡 傑 馬 法 貝 普 [拉洛] 杉
爾 [福雷] 斯 德
道 [格拉斯] 哥 諾 米
伊斯坦 [布爾] 什
'''

# Whole words and names of Taiwan with one of OpenCC's words in them. What it makes of them is no word (包羅永珍,
# 食品新增物, 資料機 for a modem) or not the name (國家安全域性, 社群大學, 部落格來).
WHOLE = '''
趙公元帥 高級中學 高級中等 高級職業 高級工業 高級商業 高級農業 高級家事 高級護理 高級小學 社區大學 程序法 搜索票
數據機 添加物 添加劑 智能障礙 智能不足 高端疫苗 博客來 高清愿 圖書集成 人像素描 運算法則 突尼斯市 腦梗塞
兼容並蓄 兼容並包 不勝枚舉 捲積雲 緊固件 的士高 全局性 局部性 剪切力 文件夾子 文件夾在 紅頭文件 口頭文件
通信用卡 少數據點 建設備受 建設備忘
'''

# Here the word as it stands is mostly NOT what OpenCC takes it for: 奔馳 is to gallop and not the car, 萬象 is
# everything and not the capital of Laos, 全局 and 布爾 are parts of other words and names. It stays, but for these
# places, where it is.
MOSTLY_ANOTHER = '''
[奔馳] 汽車 轎車 跑車 房車 休旅車 車主 車廠 車款 車牌 公司 集團 原廠 牌
輛 開 買 賣 寶馬 梅賽德斯 戴姆勒 [奔馳]
飛往 前往 抵達 飛抵 位於 首都 寮國 老撾 [萬象] 市 省 機場
[全局] 變量 變數 函數 對象 設置 作用域 模塊 模組 配置 參數 命名空間 快捷鍵
[布爾] 值 代數 型 運算 函數 變量 變數 表達式 邏輯 類型 檢索 矩陣
'''
# 一輛奔馳的賽車 is a car that races, 展開奔馳 is no purchase.
NOT_EVEN_THERE = '輛奔馳的 輛奔馳在 輛奔馳中 輛奔馳而 展開奔馳'

# Longer words in which only a part has another word in Taiwan, or a word that OpenCC would read too long: 數據報
# is a datagram, but 數據報告 is a report. And those in which a line above would keep a word that is one: 處理性能
# holds 理性能, and is no 理性 that can do something.
LONGER = {
    '打開心胸': '開啟心胸', '打開心扉': '開啟心扉', '打開心房': '開啟心房', '測試圖像': '測試影像', '在線內容': '線上內容',
    '防彈性能': '防彈效能', '飛彈性能': '飛彈效能', '優異性能': '優異效能', '處理性能': '處理效能', '推理性能': '推理效能',
    '物理性能': '物理效能', '聲明顯示': '宣告顯示', '對象限定': '物件限定', '對象限制': '物件限制', '字體系列': '字型系列',
    '高清新聞': '高畫質新聞', '變換算法': '變換演算法', '通信任務': '通訊任務',
    '用戶名稱': '使用者名稱', '用戶名單': '使用者名單', '用戶名字': '使用者名字', '用戶名為': '使用者名為',
    '文件名稱': '檔案名稱', '文件名單': '檔案名單', '文件名為': '檔案名為', '數據報告': '資料報告', '數據報表': '資料報表',
    '數據報導': '資料報導', '數據報道': '資料報道', '數據源自': '資料源自', '數據機房': '資料機房', '數據機構': '資料機構',
    '參數表示': '引數表示', '參數表達': '引數表達', '參數表明': '引數表明', '掃描儀器': '掃描儀器', '優先級別': '優先級別',
    '高級別': '高級別', '低級別': '低級別', '高級距': '高級距', '在線下載': '線上下載','狀態欄位': '狀態欄位',
    '地址欄位': '地址欄位', '註冊表單': '註冊表單', '註冊表格': '註冊表格', '註冊表示': '註冊表示', '註冊表達': '註冊表達',
    '註冊表演': '註冊表演', '註冊表明': '註冊表明', '出租車輛': '出租車輛', '出租車位': '出租車位', '模擬電子遊': '模擬電子遊',
    '操作符號': '操作符號', '操作符合': '操作符合', '運算符號': '運算符號', '運算符合': '運算符合',
    '操作數據': '操作資料', '操作數字': '操作數字', '操作數位': '操作數位', '操作數值': '操作數值', '操作數量': '操作數量',
    '操作數學': '操作數學', '操作數小時': '操作數小時', '操作數次': '操作數次', '操作數年': '操作數年',
    '觸摸屏幕': '觸控螢幕', '高清晰度': '高清晰度', '最優化': '最佳化', '性能量測': '效能量測',
}


def _opencc_dict():
    """(the opencc_dict program, the folder of the dictionaries) of the installed package."""
    import opencc
    clib = os.path.join(os.path.dirname(os.path.abspath(opencc.__file__)), 'clib')
    program = os.path.join(clib, 'bin', 'opencc_dict' + ('.exe' if os.name == 'nt' else ''))
    if not os.path.isfile(program):
        raise FileNotFoundError(program)
    return program, os.path.join(clib, 'share', 'opencc')


def read_dictionary(name):
    """{key: [forms]} of one of the installed package's .ocd2 dictionaries."""
    program, share = _opencc_dict()
    with tempfile.TemporaryDirectory() as folder:
        out = os.path.join(folder, name + '.txt')
        subprocess.run([program, '-i', os.path.join(share, name + '.ocd2'), '-o', out,
                        '-f', 'ocd2', '-t', 'text'], check=True, capture_output=True)
        with open(out, encoding='utf-8') as f:
            rows = [line.rstrip('\r\n').split('\t') for line in f if '\t' in line]
    return {key: forms.split(' ') for key, forms in rows}


def is_common_in_taiwan(char):
    """Whether char is one of the 5401 characters of Big5's level 1."""
    try:
        return char.encode('big5')[0] <= 0xC6
    except UnicodeEncodeError:
        return False


def _changed(phrase, form):
    """What a phrase that shows Simplified becomes; the phrase itself if it does not show it."""
    return ''.join(old if new in ALSO_TAIWANESE.get(old, '') else new
                   for old, new in zip(phrase, form))


def _words(variants, one_script):
    """The `words` table: {phrase: its Traditional form of Taiwan}."""
    words = {}
    for name in ('STPhrases_GeneratedFromRegionalPhrases', 'STPhrases'):
        for phrase, forms in read_dictionary(name).items():
            if max(phrase) <= '\uffff' and one_script.isdisjoint(phrase):
                forms = [''.join(variants.get(char, char) for char in form) for form in forms]
                words[phrase] = phrase if phrase in forms else _changed(phrase, forms[0])
    words.update({word: word for word in KEPT})
    changed = {phrase for phrase, form in words.items() if form != phrase}
    # the beginnings of a changed phrase that hold a character it changes
    begins = {phrase[:n] for phrase in changed for n in range(1, len(phrase) + 1)
              if words[phrase][:n] != phrase[:n]}

    def vouches(phrase):
        """Whether phrase keeps a character that a changed phrase inside it, or over its end, changes."""
        return any(phrase[at:] in begins
                   or any(phrase[at:end] in changed for end in range(at + 1, len(phrase) + 1))
                   for at in range(len(phrase)))
    return {phrase: form for phrase, form in sorted(words.items())
            if phrase in changed or vouches(phrase)}


def _in_brackets(lines):
    """(the word, the phrases it makes with its neighbours) for each line of BORDERS and MOSTLY_ANOTHER."""
    for line in lines.strip().splitlines():
        before, rest = line.split('[')
        word, after = rest.split(']')
        yield word, [*(other + word for other in before.split()), *(word + other for other in after.split())]


def _taiwan_kept(phrases, variants):
    """The `taiwan_kept` table: {phrase: what it is in Taiwan}. A phrase in which s2twp's words would change nothing
    is an error: the word is misspelt, or a new OpenCC does not have it any more."""
    def exchanged(phrase):
        out, at = '', 0
        while at < len(phrase):
            entry = next((phrase[at:end] for end in range(len(phrase), at, -1) if phrase[at:end] in phrases), None)
            out += phrases[entry] if entry else variants.get(phrase[at], phrase[at])
            at += len(entry or ' ')
        return out

    borders, other = list(_in_brackets(BORDERS)), list(_in_brackets(MOSTLY_ANOTHER))
    stay = [*(phrase for _word, made in borders for phrase in made), *WHOLE.split(), *NOT_EVEN_THERE.split(),
            *(word for word, _made in other)]
    kept = {phrase: ''.join(variants.get(char, char) for char in phrase) for phrase in stay}
    useless = [phrase for phrase, form in kept.items() if exchanged(phrase) == form]
    # 數據機房 is what OpenCC makes of it, and is here only because of 數據機
    useless += [phrase for phrase, form in LONGER.items()
                if exchanged(phrase) == form and not any(shorter in phrase for shorter in kept)]
    if useless:
        raise ValueError(f"OpenCC's words change nothing in {useless}")
    for _word, made in other:
        kept.update({phrase: exchanged(phrase) for phrase in made})
    return dict(sorted({**kept, **LONGER}.items()))


def build():
    import opencc
    to_traditional = read_dictionary('STCharacters')
    to_simplified = read_dictionary('TSCharacters')
    variants = {key: forms[0] for key, forms in read_dictionary('TWVariants').items()}

    def taiwan(char):
        standard = to_traditional[char][0]
        return variants.get(standard, standard)

    simplified = {char for char, forms in to_traditional.items()
                  if char <= '\uffff' and taiwan(char) != char
                  and not (char in forms and is_common_in_taiwan(char) and char not in NOT_TAIWANESE)}
    traditional = {char for char, forms in to_simplified.items()
                   if char <= '\uffff' and char not in forms} - simplified
    first = {name: {key: forms[0] for key, forms in sorted(read_dictionary(name).items())}
             for name in ('TWPhrases', 'TWVariantsPhrases')}
    return {
        'description': 'Made by tools/opencc_tables.py from the dictionaries of OpenCC '
                       '(https://github.com/BYVoid/OpenCC, Apache-2.0). Do not edit.',
        'opencc_version': opencc.__version__,
        'simplified_only': ''.join(sorted(simplified)),
        'traditional_only': ''.join(sorted(traditional)),
        'both': ''.join(sorted(char for char, forms in to_traditional.items()
                               if char in forms and char not in simplified
                               and any(variants.get(form, form) != char for form in forms))),
        'words': _words(variants, simplified | traditional),
        'taiwan_variants': dict(sorted(variants.items())),
        'taiwan_variant_phrases': first['TWVariantsPhrases'],
        'taiwan_phrases': first['TWPhrases'],
        'taiwan_kept': _taiwan_kept(first['TWPhrases'], variants),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='write nothing; exit 1 if it differs')
    args = parser.parse_args()
    # one line for each table: with one for each entry the file has 7,600
    text = '{\n' + ',\n'.join(
        f'{json.dumps(name)}: {json.dumps(table, ensure_ascii=False, separators=(",", ":"))}'
        for name, table in build().items()) + '\n}\n'
    if args.check:
        with open(FILE, encoding='utf-8') as f:
            same = f.read() == text
        print('up to date' if same else f'{FILE} differs: run tools/opencc_tables.py')
        return 0 if same else 1
    with open(FILE, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    print(f'wrote {FILE}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
