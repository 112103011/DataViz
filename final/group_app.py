# ==============================================================================
# 1. 套件匯入與全域常數設定
# ------------------------------------------------------------------------------
# 【白話說明】
# 這一區就像「準備工具箱」與「設定固定規則」：
# 先把需要用到的 Python 工具（抓取網路資料、整理表格、畫圖、做網頁）載入進來，
# 再把年份範圍、官方網址、圖表名稱等固定不變的資料先寫好，方便後面重複使用。
# ==============================================================================
import io  # 處理記憶體中的檔案串流（不用真的把下載的檔案存到硬碟也能直接讀取）
import json  # 解析政府開放平台回傳的 JSON 格式目錄資料
import re  # 正規表示法：用來從網址或文字中搜尋特定格式（例如找出「2023」這種四位數年份）
import zipfile  # 解壓縮工具（民航局的 .ods 檔案本質上是一個壓縮檔）
import xml.etree.ElementTree as ET  # 讀取並解析 XML 標籤結構（用來從 .ods 裡挖出每月人數）
from urllib.parse import urljoin  # 把「相對網址」與「主網站網址」組合成完整可下載的網址

import altair as alt  # 主要的統計圖表繪製工具（長條圖、折線圖、散點圖、熱力圖、區域圖）
import pandas as pd  # 資料整理工具，把雜亂的表格整理成好計算的 DataFrame 格式
import pydeck as pdk  # 互動式地圖繪製工具（用來畫第 7 張臺灣機場分布地圖）
import requests  # 負責連線到網路上抓取政府公開資料的工具
import streamlit as st  # 負責把 Python 程式變成互動式網頁儀表板的框架

# 設定要統計的年份清單：range(2015, 2026) 代表 2015 到 2025 年（Python 的結束數字不包含本身）
YEARS = list(range(2015, 2026))

# 民航局「各機場營運量」網頁網址
CAA = "https://www.caa.gov.tw/article.aspx?a=1736"

# 移民署 CSV 檔案中「每日全臺入出境總人數」的欄位名稱
TOTAL = "入出境總人數_小計"

# 網頁側邊欄與主畫面要顯示的 7 張圖表名稱清單（順序會影響選單排列）
NAMES = [
    "各機場入出境長條圖",
    "機場與港口入出境長條圖",
    "機場旅客折線圖",
    "入出境散點圖",
    "日均入出境熱力圖",
    "各機場出境堆疊區域圖",
    "臺灣機場入出境人次分布地圖",
]

# 統一整理可能發生的錯誤類型（例如：網路斷線、資料缺漏、壓縮檔損毀、格式錯誤）
# 這樣後面遇到政府網站暫時連不上時，程式可以顯示友善警告，不會整個當機
ERRORS = (requests.RequestException, ValueError, KeyError, zipfile.BadZipFile, ET.ParseError)


# ==============================================================================
# 2. 資料抓取、解析與快取函式
# ------------------------------------------------------------------------------
# 【白話說明】
# 這一區負責「自動上網抓官方資料」並「清理成乾淨的表格」。
# 加上 @st.cache_data(ttl=86400) 代表「資料快取 24 小時（86400 秒）」：
# 第一次開啟網頁會上網下載，之後 24 小時內切換年份或圖表都直接讀暫存，速度會快很多。
# ==============================================================================
def phase(y):
    """依據年份回傳對應的疫情階段標籤。"""
    # 2019 以前算「疫情前」、2020~2022 算「疫情期間」、2023 以後算「疫情後」
    return "疫情前" if y < 2020 else "疫情期間" if y < 2023 else "疫情後"


# 兩個來源共用這個下載入口。回傳的 bytes 直接交給 CSV 或 ODS 解析器，無須建立 data 資料夾。
def fetch(url):
    """發送 HTTP GET 請求並回傳原始位元組內容。"""
    # timeout=(8, 30) 表示最多等 8 秒連線、30 秒下載，避免網路卡住時網頁無限轉圈
    response = requests.get(url, timeout=(8, 30))
    # 如果網址失效（例如出現 404 找不到網頁），主動回報錯誤給外層處理
    response.raise_for_status()
    return response.content


@st.cache_data(ttl=86400)
def immigration_links():
    """從政府資料開放平台取得各年度移民署入出境 CSV 下載連結。"""
    # 讀取政府資料開放平台（資料集編號 169891）的目錄清單
    # 目錄提供每年實際下載網址。只挑 All 檔案，避免將分項檔和全體資料重複計算。
    records = json.loads(fetch("https://data.gov.tw/api/v2/rest/dataset/169891"))["result"]["distribution"]
    # 逐一檢查目錄裡的每個檔案說明，找出符合「YYYY-DailyImmigPort-All」格式的 CSV 下載網址
    # 回傳格式範例：{2015: "https://...", 2016: "https://...", ...}
    return {
        int(m[1]): r["resourceDownloadUrl"]
        for r in records
        if (m := re.search(r"(20\d\d)-DailyImmigPort-All", r["resourceDescription"], re.I))
    }


@st.cache_data(ttl=86400)
def daily(y, url):
    """下載並清理單一年度的移民署每日入出境資料。"""
    # 下載 CSV 並用 pandas 讀成表格（utf-8-sig 可避免中文開頭出現亂碼）
    frame = pd.read_csv(io.BytesIO(fetch(url)), encoding="utf-8-sig", dtype=str)
    # 去除欄位名稱前後多餘的空白
    frame.columns = frame.columns.str.strip()
    # 取出「日期」欄位（例如 20230101）轉成標準日期格式，並設為表格的索引（Index）
    frame.index = pd.to_datetime(frame.pop("日期").str.strip(), format="%Y%m%d")

    # 檢查資料品質：如果日期有重複，或裡面混入不屬於該年度的日期，就判定資料有誤
    if frame.index.has_duplicates or not (frame.index.year == y).all():
        raise ValueError("日期重複或與年度不符")

    # 把每個欄位的人數文字（例如 "12,345"）去掉千分位逗號，轉成真正可加減乘除的數字
    for c in frame:
        frame[c] = pd.to_numeric(frame[c].str.replace(",", "", regex=False), errors="raise")

    # 確認「入出境總人數_小計」沒有空白缺值
    if frame[TOTAL].isna().any():
        raise ValueError("每日總人次有缺值")
    return frame


@st.cache_data(ttl=86400)
def passenger_links():
    """從民航局網頁解析各年度機場營運量 .ods 檔案下載連結。"""
    # 下載民航局網頁的 HTML 原始碼
    html = fetch(CAA).decode("utf-8-sig")
    # 搜尋標題長得像「112年1~12月.ods」的超連結
    matches = re.findall(r'href="([^"]+)"[^>]*title="(\d+)年1[~～至]12月\.ods"', html)
    # 民國年 + 1911 = 西元年（例如 112 + 1911 = 2023），並把網址補成完整連結
    return {int(y) + 1911: urljoin(CAA, link) for link, y in matches}


@st.cache_data(ttl=86400)
def passenger_counts(y, url):
    """解壓縮 .ods 檔案並解析 XML，擷取該年度 1 至 12 月的旅客人次。"""
    # .ods 是開放文件試算表格式，解壓縮後裡面的 content.xml 存有所有表格文字
    # ODS 以 ZIP 封裝。content.xml 包含試算表內容，直接從記憶體解壓即可跨平台讀取。
    with zipfile.ZipFile(io.BytesIO(fetch(url))) as archive:
        xml = ET.fromstring(archive.read("content.xml"))

    active = False  # 標記目前是否正在讀取「目標年份」的區塊
    months = {}     # 用來存放 {1: 1月人數, 2: 2月人數, ..., 12: 12月人數}

    # 逐列掃描試算表中的每一行（table-row）
    for row in xml.findall(".//{*}table-row"):
        if len(row) < 3:
            continue
        # 取得該列第 1 格的文字（例如 "112年" 或 "1月"）
        label = "".join(row[0].itertext()).strip()
        # 如果遇到「○○年」，確認是否為我們要找的那一年（西元年 - 1911 = 民國年）
        if re.fullmatch(r"\d+年", label):
            active = label == f"{y - 1911}年"
        # 如果正在目標年份區塊內，且該列開頭是「1月」~「12月」
        m = re.fullmatch(r"(\d+)月", label)
        if active and m:
            cell = row[2]  # 第 3 格為旅客總人數
            # 優先讀取儲存格背後的原始數值；若沒有則讀取畫面上顯示的文字（並去掉逗號與修正符號 ⓡ）
            number = cell.get("{urn:oasis:names:tc:opendocument:xmlns:office:1.0}value")
            displayed = "".join(cell.itertext()).replace(",", "").strip().removeprefix("ⓡ").strip()
            months[int(m[1])] = int(float(number or displayed))

    # 確認 1 到 12 月都有成功抓到，缺任何一個月都視為格式異常
    if set(months) != set(range(1, 13)):
        raise ValueError("年報月份或表格格式不完整")
    return months


def collect(index, loader):
    """依所選年份批次下載資料，若部分年份失敗則顯示警告而不中斷程式。"""
    result = {}
    try:
        links = index()  # 先取得所有年份的下載連結清單
    except ERRORS as exc:
        st.warning(f"無法讀取官方資料目錄：{exc}")
        return result

    # 針對使用者目前選擇的年份（全部年份 或 單一年份）逐一下載
    for y in years:
        try:
            result[y] = loader(y, links[y])
        except ERRORS as exc:
            # 某一年沒抓到只會跳出黃色提示條，不會讓整頁崩潰
            st.warning(f"{y} 年資料未載入：{exc}")
    return result


# ==============================================================================
# 3. 頁面設定、側邊欄控制與共用座標變數
# ------------------------------------------------------------------------------
# 【白話說明】
# 這一區負責「網頁外觀與左邊選單」：
# 設定網頁分頁標題、大標題、左側的「年份」與「圖表種類」下拉選單，
# 並根據使用者的選擇，決定共用時間軸的圖表的 X 軸要顯示「年份」還是「1月~12月」。
# ==============================================================================
st.set_page_config(page_title="小組交通統計", layout="wide")  # 設定網頁分頁標題與寬版版面
st.title("2015–2025 台灣機場與入出境統計")  # 網頁最上方大標題

# 左側邊欄：年份選擇器（None 代表「全部年份」）
year = st.sidebar.selectbox(
    "年份",
    [None, *YEARS],
    format_func=lambda y: "全部年份（年度比較）" if y is None else f"{y} 年（{phase(y)}）",
)

# 左側邊欄：圖表種類選擇器（預設顯示「全部圖表」，若網址帶 ?view=heatmap 則直接跳到熱力圖）
choices = ["全部圖表", *NAMES]
choice = st.sidebar.selectbox(
    "圖表種類",
    choices,
    index=choices.index(NAMES[4]) if st.query_params.get("view") == "heatmap" else 0,
)

# 判斷使用者目前是看「全部年份比較（annual=True）」還是「單一年份（annual=False）」
annual = year is None
years = YEARS if annual else [year]  # 要載入的年份清單
axis = "年份" if annual else "月份"  # X 軸的名稱
labels = [str(y) for y in YEARS] if annual else [f"{m}月" for m in range(1, 13)]  # X 軸刻度文字

# 設定多張長條圖與折線圖共用的 X 軸外觀（水平顯示文字、不旋轉角度）
x = alt.X(
    f"{axis}:O",
    sort=labels,
    scale=alt.Scale(type="band", domain=labels, paddingOuter=0),
    axis=alt.Axis(title=None, labelAngle=0, labelOverlap=True),
)

# 決定畫面上要顯示哪些圖表（選「全部圖表」就全部畫出來，否則只畫選中的那一張）
visible = NAMES if choice == "全部圖表" else [choice]

# 顯示資料來源超連結與目前檢視模式副標題
st.caption("資料來源：[移民署入出境歷史資料](https://data.gov.tw/dataset/169891) ｜ [民航局各機場營運量](https://www.caa.gov.tw/article.aspx?a=1736)")
st.subheader("年度比較" if annual else f"{year} 年各月份比較")


# ==============================================================================
# 4. 共用繪圖輔助函式
# ------------------------------------------------------------------------------
# 【白話說明】
# 因為很多張圖表下方都要加上一條「疫情前（2015–2019）｜疫情期間（2020–2022）｜疫情後（2023–2025）」
# 的色塊橫帶，所以把這個「在圖表底下貼上時期色帶」的功能寫成共用工具 plot()，
# 避免每張圖都要重寫一次相同的程式碼。
# ==============================================================================
def get_buckets(data):
    """依據年度比較或單年檢視，回傳對應的分組索引（年份或月份）。"""
    # 如果看全部年份，就按「年份」分組統計；如果看單一年份，就按「1月~12月」分組統計
    return pd.Index(
        data.index.year.astype(str) if annual else [f"{m}月" for m in data.index.month],
        name=axis,
    )


def plot(chart, chart_width="container", background=None):
    """在主圖表下方拼接「疫情前／疫情期間／疫情後」階段橫帶並輸出至 Streamlit。"""
    # 計算三個疫情階段在 X 軸上各自佔幾格（0~5格為疫情前、5~8格為疫情期間、8~11格為疫情後）
    if annual:
        groups = [
            (0, 5, "疫情前", "2015–2019"),
            (5, 8, "疫情期間", "2020–2022"),
            (8, 11, "疫情後", "2023–2025"),
        ]
    else:
        # 單一年份檢視時，整條橫帶都顯示該年的疫情階段
        groups = [(0, 12, phase(year), f"{year} 年")]

    # 整理成繪製底部色帶所需的座標表格（起點、終點、文字置中點）
    rows = [
        {"起": lo, "迄": hi, "中": (lo + hi) / 2, "階段": name, "期間": span}
        for lo, hi, name, span in groups
    ]
    scale = alt.Scale(domain=[0, len(labels)], nice=False, zero=False)
    band = alt.Chart(pd.DataFrame(rows))

    # 畫出底部的三個色塊矩形（藍灰＝疫情前、棕紅＝疫情期間、深綠＝疫情後）
    blocks = band.mark_rect().encode(
        x=alt.X("起:Q", scale=scale, axis=None),
        x2="迄:Q",
        color=alt.Color(
            "階段:N",
            legend=None,
            scale=alt.Scale(
                domain=["疫情前", "疫情期間", "疫情後"],
                range=["#23546a", "#75452f", "#35614d"],
            ),
        ),
    )
    # 在每個色塊正中央印上白色文字（第一行：階段名稱，第二行：年份區間）
    center = alt.X("中:Q", scale=scale, axis=None)
    heading = band.mark_text(color="white", fontSize=13, fontWeight="bold").encode(
        x=center, y=alt.value(12), text="階段:N"
    )
    dates = band.mark_text(color="white", fontSize=11).encode(
        x=center, y=alt.value(30), text="期間:N"
    )
    strip = (blocks + heading + dates).properties(height=42, width=chart_width)

    # 使用 alt.vconcat 把「主圖表（上）」與「疫情時期色帶（下）」垂直黏在一起
    figure = alt.vconcat(
        chart.properties(width=chart_width), strip, spacing=4
    ).resolve_scale(x="independent", color="independent")

    # 若圖表有指定背景色（例如深色主題 #191818 或白底 #ffffff），統一調整文字與格線顏色
    if background:
        ink = "#e9e9ed" if background == "#191818" else "#434753"
        figure = (
            figure.properties(
                background=background,
                padding={"top": 12, "bottom": 12, "left": 12, "right": 12},
            )
            .configure_axis(labelColor=ink, titleColor=ink, gridColor="#424047", domain=False, ticks=False)
            .configure_legend(labelColor=ink, titleColor=ink)
            .configure_title(color=ink, anchor="start", fontSize=20)
            .configure_view(stroke=None)
        )

    # 將最終組合好的圖表顯示到 Streamlit 網頁上
    st.altair_chart(
        figure.configure_axisX(labelAngle=0),
        theme=None if background else "streamlit",
        width="stretch" if chart_width == "container" else "content",
    )


# ==============================================================================
# 圖表 1：各機場入出境長條圖
# ------------------------------------------------------------------------------
# 【白話說明】
# 比較臺灣各主要機場的入出境人次（堆疊長條圖，不同顏色代表不同機場）。
# ==============================================================================
def draw_airport_bar(data):
    """繪製各機場入出境人次的堆疊長條圖。"""
    buckets = get_buckets(data)
    # 篩選出欄位名稱以「機場小計」結尾的欄位（例如松山機場小計、高雄機場小計...）
    a = data.filter(regex="機場小計$").copy()
    # 把欄位名稱後面的「小計」兩個字拿掉，圖例會比較簡潔
    a.columns = a.columns.str.removesuffix("小計")
    # 移民署資料中桃園機場分為一期與二期航廈，這裡直接取兩期合計作為「桃園機場」
    a["桃園機場"] = data["桃園一_二期合計"]

    unit = "入出境人次"
    # 依年份（或月份）加總，並將寬表格轉成 Altair 繪圖需要的長表格格式（melt）
    # 先按年或月加總，再將每座機場由一個欄位轉成一列。每列代表一個期間內的一座機場。
    table = a.groupby(buckets).sum(min_count=1).reset_index().melt(
        id_vars=axis, var_name="機場", value_name=unit
    )
    # 建立堆疊長條圖，滑鼠移上去可看精確人次
    chart = alt.Chart(table).mark_bar().encode(
        x=x,
        y=alt.Y(f"{unit}:Q", stack="zero"),
        color="機場:N",
        tooltip=[axis, "機場", alt.Tooltip(f"{unit}:Q", format=",.0f")],
    )
    plot(chart)


# ==============================================================================
# 圖表 2：機場與港口入出境長條圖
# ------------------------------------------------------------------------------
# 【白話說明】
# 不分機場或港口，統計全臺灣所有海空口岸的入出境總人次長條圖。
# ==============================================================================
def draw_total_bar(data):
    """繪製全臺機場與港口入出境總人次的長條圖。"""
    buckets = get_buckets(data)
    # 取出「入出境總人數_小計」欄位，依年份（或月份）加總
    # 小計已包含各查驗站。若再加一次機場或港口的明細，就會高估總人次。
    table = data[TOTAL].groupby(buckets).sum(min_count=1).rename("人次").reset_index()
    chart = alt.Chart(table).mark_bar().encode(
        x=x,
        y="人次:Q",
        tooltip=[axis, "人次"],
    )
    plot(chart)


# ==============================================================================
# 圖表 3：機場旅客折線圖（資料來源：民航局，多年度 1–12 月比較折線圖）
# ------------------------------------------------------------------------------
# 【白話說明】
# 這張圖改用「民航局」的每月旅客統計，X 軸固定為 1~12 月，
# 把每一年畫成一條折線疊在一起比較淡旺季變化，並用三種顏色區分疫情前／中／後。
# ==============================================================================
def draw_passenger_line():
    """讀取民航局各機場營運量，繪製 1–12 月多年度比較折線圖，並依疫情階段分色。"""
    with st.spinner("正在讀取民航局旅客資料…"):
        passengers = collect(passenger_links, passenger_counts)

    target_years = years
    rows = []
    # 把每一年 1~12 月的旅客人數整理成一筆一筆的紀錄，並除以 10000 換算成「萬人次」
    for y in target_years:
        counts = passengers.get(y)
        if not counts:
            continue
        p = phase(y)
        for m in range(1, 13):
            if m in counts:
                rows.append({
                    "年份": f"{y}（{p}）",
                    "純年份": str(y),
                    "階段": p,
                    "月份": m,
                    "旅客萬人次": counts[m] / 10000,
                })

    if not rows:
        st.info("目前沒有可供繪製折線圖的民航局資料。")
        return

    df = pd.DataFrame(rows)
    phase_order = ["疫情前", "疫情期間", "疫情後"]

    chart = (
        alt.Chart(df)
        # mark_line 畫折線，point 設定每個月份轉折點加上實心圓點
        .mark_line(point=alt.OverlayMarkDef(filled=True, size=45), strokeWidth=2.4)
        .encode(
            # X 軸固定顯示 1 到 12 月
            x=alt.X(
                "月份:O",
                sort=list(range(1, 13)),
                scale=alt.Scale(type="band", domain=list(range(1, 13)), paddingOuter=0.15),
                axis=alt.Axis(title="月份", labelAngle=0, labelFontSize=13, titleFontSize=14),
            ),
            # Y 軸顯示旅客萬人次，自動調整刻度上限
            y=alt.Y(
                "旅客萬人次:Q",
                title="旅客萬人次",
                scale=alt.Scale(nice=True),
                axis=alt.Axis(labelFontSize=13, titleFontSize=14),
            ),
            # 依疫情階段上色（藍＝疫情前、橘紅＝疫情期間、綠＝疫情後），圖例放在底部橫向排列
            color=alt.Color(
                "階段:N",
                title="疫情階段",
                scale=alt.Scale(
                    domain=phase_order,
                    range=["#4ea8de", "#e76f51", "#52b788"],
                ),
                legend=alt.Legend(
                    orient="bottom",
                    direction="horizontal",
                    labelFontSize=13,
                    titleFontSize=13,
                    symbolType="circle",
                    symbolSize=140,
                    symbolStrokeWidth=0,
                ),
            ),
            # detail="純年份:N" 是關鍵設定：讓同一個疫情階段的不同年份各自畫成獨立折線，不會黏成一條
            # 同一階段有多個年份。用年份分線，避免把不同年份的同月份接在一起。
            detail="純年份:N",
            # 滑鼠移到折線圓點上時，顯示該點的年份、疫情時期、月份與精確旅客數
            tooltip=[
                alt.Tooltip("純年份:N", title="年份"),
                alt.Tooltip("階段:N", title="時期"),
                alt.Tooltip("月份:O", title="月份"),
                alt.Tooltip("旅客萬人次:Q", title="旅客萬人次", format=",.2f"),
            ],
        )
        .properties(height=520)  # 設定圖表高度為 520 像素，讓線條上下拉開更清楚
        .configure_axis(labelColor="#e9e9ed", titleColor="#e9e9ed", gridColor="#333338")
        .configure_legend(labelColor="#e9e9ed", titleColor="#e9e9ed")
    )

    st.altair_chart(chart, width="stretch")


# ==============================================================================
# 圖表 4：入出境散點圖
# ------------------------------------------------------------------------------
# 【白話說明】
# 橫軸是「平均每日出境人次」、縱軸是「平均每日入境人次」，每個圓點代表一年（或一個月）。
# 可以觀察出境與入境人數是否對稱，以及疫情期間圓點明顯縮到左下角（人數驟減）的現象。
# ==============================================================================
def draw_scatter(data):
    """繪製平均每日出境與入境人次的散點圖，並依疫情階段著色。"""
    buckets = get_buckets(data)
    # 分別把所有「入境查驗」欄位加總、所有「出境查驗」欄位加總
    points = pd.DataFrame({
        d: data.filter(regex=d + "查驗$").sum(axis=1, min_count=1)
        for d in ["入境", "出境"]
    })
    # 計算每年（或每月）的日平均並四捨五入
    # 先橫向加總同一天的查驗站，再縱向平均各天。年度模式下，每個有資料的日期權重相同。
    table = points.groupby(buckets).mean().round().reset_index()
    # 幫每一筆資料標上「疫情前／疫情期間／疫情後」標籤作為圓點顏色
    table["時期"] = table[axis].map(lambda v: phase(int(v) if annual else year))

    chart = alt.Chart(table).mark_circle(size=100).encode(
        x=alt.X("出境:Q", title="平均每日出境人次"),
        y=alt.Y("入境:Q", title="平均每日入境人次"),
        color="時期:N",
        tooltip=[axis, "時期", "出境", "入境"],
    ).configure_axisX(labelAngle=0)
    st.altair_chart(chart, width="stretch")


# ==============================================================================
# 圖表 5：日均入出境熱力圖
# ------------------------------------------------------------------------------
# 【白話說明】
# 用顏色深淺代表人潮多寡（淺藍＝人少、深藍＝人多）：
# 看全部年份時，橫軸是年份、縱軸是 1~12 月；看單一年份時，橫軸是月份、縱軸是 1~31 日。
# 可以一眼看出 2020~2022 整片變淺色，以及寒暑假、春節連假的高峰。
# ==============================================================================
def draw_heatmap(data):
    """繪製各年份月份日均運量（或單年每日運量）的熱力圖。"""
    buckets = get_buckets(data)
    if annual:
        # 年度比較模式：計算各年各月的「平均每日人次」
        row, measure = "月份", "平均每日人次"
        # 每個年月各算一次日平均，可降低月份天數差異的影響。十一年資料齊全時共有 132 格。
        table = (
            data[TOTAL]
            .groupby([buckets, data.index.month.rename(row)])
            .mean()
            .round()
            .rename(measure)
            .reset_index()
        )
        count = 12  # 縱軸共 12 個月
    else:
        # 單年檢視模式：直接呈現該年每一天的「當日人次」
        row, measure = "日", "當日人次"
        # 單年模式保留真實日期。二月三十日等不存在的日期會留白，與零人次有不同意義。
        table = pd.DataFrame({axis: buckets, row: data.index.day, measure: data[TOTAL].to_numpy()})
        count = 31  # 縱軸最多 31 日

    # 設定每個小方格的寬度與高度
    cell_width, cell_height = (72, 36) if annual else (64, 24)
    rows = list(range(1, count + 1))

    chart = alt.Chart(table).mark_rect(strokeWidth=0.35, stroke="#c6d8e7").encode(
        x=alt.X(
            f"{axis}:O",
            scale=alt.Scale(type="band", domain=labels, padding=0),
            axis=alt.Axis(title=axis, labelAngle=0, labelPadding=8),
        ),
        y=alt.Y(
            f"{row}:O",
            scale=alt.Scale(type="band", domain=rows, padding=0),
            axis=alt.Axis(
                title=list(row),
                titleAngle=0,
                titleLineHeight=19,
                titleFontSize=15,
                titlePadding=12,
                labelAngle=0,
            ),
        ),
        # 顏色漸層：人數越少越接近淺藍 (#d6e5f2)，越多越接近深藍 (#08488f)
        color=alt.Color(
            f"{measure}:Q",
            title="日均運量" if annual else "當日人次",
            scale=alt.Scale(range=["#d6e5f2", "#83b9d8", "#277ab6", "#08488f"]),
            legend=alt.Legend(
                orient="right",
                direction="vertical",
                format=",.0f",
                gradientLength=245,
                titleOrient="top",
            ),
        ),
        tooltip=[axis, row, alt.Tooltip(f"{measure}:Q", format=",d")],
    ).properties(
        height=count * cell_height,
        title="2015–2025 各月份日均入出境熱力圖" if annual else f"{year} 年每日入出境熱力圖",
    )
    # 搭配白底與底部疫情階段色帶輸出
    plot(chart, chart_width=len(labels) * cell_width, background="#ffffff")


# ==============================================================================
# 圖表 6：各機場出境堆疊區域圖
# ------------------------------------------------------------------------------
# 【白話說明】
# 呈現每月從臺灣各機場「出境」的人數變化（單位：萬人次），採用深色背景。
# 獨立列出桃園、高雄、松山、台中四大機場，其餘小型機場合併為「其他機場」。
# ==============================================================================
def draw_outbound_area(data):
    """繪製主要機場與其他機場每月出境萬人次的深色背景堆疊區域圖。"""
    a = pd.DataFrame(index=data.index)
    # 桃園機場出境人數 ＝ 第一航廈出境 ＋ 第二航廈出境
    a["桃園機場"] = data["桃園一期出境查驗"] + data["桃園二期出境查驗"]
    # 依序取出高雄、松山、台中機場的出境人數
    for airport in ["高雄機場", "松山機場", "台中機場"]:
        a[airport] = data[airport + "出境查驗"]
    # 找出其餘所有「○○機場出境查驗」欄位，扣掉上面三個機場後加總成「其他機場」
    others = data.filter(regex="機場出境查驗$").drop(
        columns=[airport + "出境查驗" for airport in ["高雄機場", "松山機場", "台中機場"]]
    )
    a["其他機場"] = others.sum(axis=1, min_count=1)
    # 將人數除以 10000，換算成「萬人次」
    a = a / 10000

    unit = "出境萬人次"
    airports = list(a.columns)
    # 把每日資料按「年月」加總成每月總出境萬人次
    # 以完整年月分組，避免把不同年份的一月合併。年度總覽仍保留每月的起伏。
    monthly = a.groupby(a.index.to_period("M")).sum(min_count=1)
    monthly.index = monthly.index.to_timestamp().rename("年月")

    # 轉換為繪圖用長表格，並設定堆疊順序（桃園在最底層、其他機場在最上層）
    table = monthly.reset_index().melt(id_vars="年月", var_name="機場", value_name=unit)
    table["排序"] = table["機場"].map({name: j for j, name in enumerate(airports)})

    chart = alt.Chart(table).mark_area(opacity=0.94).encode(
        x=alt.X(
            "年月:T",
            title=axis,
            axis=alt.Axis(
                format="%Y" if annual else "%m",
                tickCount="year" if annual else "month",
                labelAngle=0,
            ),
        ),
        y=alt.Y(
            f"{unit}:Q",
            title="每月出境人次（萬人次）",
            stack="zero",
            axis=alt.Axis(gridDash=[3, 4]),
        ),
        color=alt.Color(
            "機場:N",
            title="機場名稱",
            scale=alt.Scale(
                domain=airports,
                range=["#304081", "#4963b9", "#659bd2", "#dda54d", "#a6acb5"],
            ),
        ),
        order=alt.Order("排序:Q", sort="ascending"),
        tooltip=[
            alt.Tooltip("年月:T", format="%Y-%m"),
            "機場",
            alt.Tooltip(f"{unit}:Q", format=",.2f"),
        ],
    ).properties(
        height=320,
        title=f"{'2015至2025' if annual else year}年各機場出境人口數",
    )
    # 搭配深色背景 (#191818) 與底部疫情階段色帶輸出
    plot(chart, background="#191818")


# ==============================================================================
# 圖表 7：臺灣機場入出境人次分布地圖
# ------------------------------------------------------------------------------
# 【白話說明】
# 在臺灣地圖上標出 7 座主要機場的地理位置（經緯度），
# 藍色圓圈面積越大代表該機場在選定期間的入出境人次越多，下方附上精確數字明細表。
# ==============================================================================
def draw_airport_map(days):
    """使用 PyDeck 繪製 7 座機場的入出境人次分布地圖與明細表格。"""
    available = sorted(days, reverse=True)
    # 如果側邊欄選的是「全部年份」，地圖上方會多一個「地圖年份」下拉選單供切換
    if annual:
        map_year = st.selectbox(
            "地圖年份",
            available,
            key="map_year",
            format_func=lambda y: f"{y} 年（{phase(y)}）",
        )
    else:
        map_year = year

    frame = days[map_year]
    # 提供「地圖月份」下拉選單，可選「全年」或單一月份
    month = st.selectbox(
        "地圖月份",
        [0, *sorted(frame.index.month.unique())],
        format_func=lambda m: f"{m} 月" if m else "全年",
        key="map_month",
    )
    if month:
        frame = frame[frame.index.month == month]

    st.caption("藍色圓圈越大，代表該機場在所選期間的入出境人次越多。")
    # 定義 7 座機場的：(顯示名稱, 資料欄位前綴清單, 緯度, 經度)
    # 這裡只存機場位置和官方欄位的對照。人次由所選年度的線上資料計算。
    places = [
        ("桃園機場", ["桃園一期", "桃園二期"], 25.0777, 121.2328),
        ("松山機場", ["松山機場"], 25.0697, 121.5525),
        ("臺中機場", ["台中機場"], 24.2647, 120.6206),
        ("臺南機場", ["台南機場"], 22.9504, 120.2058),
        ("高雄機場", ["高雄機場"], 22.5771, 120.3500),
        ("花蓮機場", ["花蓮機場"], 24.0231, 121.6178),
        ("金門機場", ["金門機場"], 24.4279, 118.3592),
    ]

    # 計算每座機場在選定期間的入境人次、出境人次與合計人次
    rows = []
    for name, prefixes, lat, lon in places:
        inbound = [p + "入境查驗" for p in prefixes]
        outbound = [p + "出境查驗" for p in prefixes]
        if not all(c in frame for c in inbound + outbound):
            continue
        entered = int(frame[inbound].sum().sum())
        exited = int(frame[outbound].sum().sum())
        rows.append(
            dict(name=name, lat=lat, lon=lon, entered=entered, exited=exited, total=entered + exited)
        )

    if not rows or max(r["total"] for r in rows) <= 0:
        st.info("所選範圍沒有可繪製的入出境人次。")
        return

    # 依合計人次由高到低排序，並用平方根比例計算圓圈半徑（讓圓圈「面積」與人數成正比）
    points = pd.DataFrame(rows).sort_values("total", ascending=False)
    circles = points[points["total"] > 0].copy()
    # 每次篩選都會重新設定最大半徑。跨年比較請讀表格人次，小圓另有 4 像素的顯示下限。
    circles["radius"] = (circles["total"] / circles["total"].max()) ** 0.5 * 14000
    # 幫數字加上千分位逗號（例如 1,234,567），方便滑鼠懸停提示閱讀
    for c in ["entered", "exited", "total"]:
        circles[c + "_text"] = circles[c].map("{:,}".format)

    # 建立地圖上的藍色圓點圖層
    layer = pdk.Layer(
        "ScatterplotLayer",
        data=circles,
        get_position="[lon, lat]",
        get_radius="radius",
        get_fill_color=[44, 120, 211, 180],
        radius_min_pixels=4,
        pickable=True,
    )
    # 設定地圖初始視角（對準臺灣中心點緯度 23.7、經度 120.55）與滑鼠提示文字
    deck = pdk.Deck(
        layers=[layer],
        map_style="light",
        initial_view_state=pdk.ViewState(latitude=23.7, longitude=120.55, zoom=6.55),
        tooltip={
            "text": "{name}\n入境：{entered_text} 人次\n出境：{exited_text} 人次\n合計：{total_text} 人次"
        },
    )
    st.pydeck_chart(deck, height=550)
    st.caption(f"{map_year} 年（{phase(map_year)}）｜本圖選列 7 座機場，桃園合計第一、第二航廈。")

    # 在地圖下方附上乾淨的數據明細表
    table = points[["name", "entered", "exited", "total"]].copy()
    table.columns = ["機場", "入境人次", "出境人次", "合計人次"]
    st.dataframe(table, hide_index=True)


# ==============================================================================
# 5. 主程式執行流程（資料載入與圖表分派）
# ------------------------------------------------------------------------------
# 【白話說明】
# 這一區是整個網頁的「總指揮」：
# 1. 如果使用者要看的圖表需要用到「移民署每日資料」，就先去下載並合併所有年份的表格。
# 2. 接著依照使用者選擇的圖表清單，一張一張呼叫對應的繪圖函式畫在網頁上。
# ==============================================================================
days = {}
# 只要目前要顯示的圖表不只有圖表 3（民航局折線圖），就需要讀取移民署每日資料
if any(n != NAMES[2] for n in visible):
    with st.spinner("正在讀取移民署資料…"):
        days = collect(immigration_links, daily)
    # 檢查每一年抓到的天數是否完整（例如最新年份可能還沒過完一整年，只有部分天數）
    for y, frame in days.items():
        expected = len(pd.date_range(f"{y}-01-01", f"{y}-12-31"))
        if len(frame) != expected:
            st.warning(f"{y} 年有 {len(frame)} 天資料，圖表只統計已公布日期。")

# 把各年度的每日表格上下接成一張總表，並依日期先後排序
data = pd.concat(days.values()).sort_index() if days else pd.DataFrame()

# 建立「圖表名稱 -> 對應繪圖函式」的對照表（這 5 張圖都直接吃移民署總表 data）
DAILY_CHARTS = {
    NAMES[0]: draw_airport_bar,    # 各機場入出境長條圖
    NAMES[1]: draw_total_bar,      # 機場與港口入出境長條圖
    NAMES[3]: draw_scatter,        # 入出境散點圖
    NAMES[4]: draw_heatmap,        # 日均入出境熱力圖
    NAMES[5]: draw_outbound_area,  # 各機場出境堆疊區域圖
}

# 依序在網頁上畫出使用者選擇的圖表
for name in visible:
    st.subheader(name)  # 印出每張圖表的小標題
    if name == NAMES[2]:
        # 圖表 3 使用民航局資料，獨立呼叫
        draw_passenger_line()
    elif name == NAMES[6] and days:
        # 圖表 7（地圖）需要按年份分開挑資料，傳入字典 days
        draw_airport_map(days)
    elif name in DAILY_CHARTS and not data.empty:
        # 其餘 5 張圖表直接把合併後的總表 data 交給對應的函式繪製
        try:
            DAILY_CHARTS[name](data)
        except ERRORS as exc:
            st.warning(f"官方資料欄位無法讀取：{exc}")
