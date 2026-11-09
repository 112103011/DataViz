import pandas as pd
import streamlit as st

st.write("學號: 112103011  姓名: 黃沛鈞")

df = pd.read_csv("https://apiservice.mol.gov.tw/OdService/download/A17030000J-000016-wWs")

# 清理各欄位數值
df["消費者物價-指數"] = df["消費者物價-指數"].astype(str).str.extract(r"([-+]?\d+(?:\.\d+)?)").astype(float)
df["工業及服務業平均月薪資（元）"] = df["工業及服務業平均月薪資（元）"].astype(str).str.extract(r"([-+]?\d+(?:\.\d+)?)").astype(float)
df["基本工資（金額）-月薪"] = df["基本工資（金額）-月薪"].astype(str).str.extract(r"([-+]?\d+(?:\.\d+)?)").astype(float)
df["基本工資（金額）-時薪"] = df["基本工資（金額）-時薪"].astype(str).str.extract(r"([-+]?\d+(?:\.\d+)?)").astype(float)

# 自動取得第一個欄位的名稱當作 X 軸時間 (通常是 '期間' 或 '年月')
time_col = df.columns[0]

# 將 DataFrame 組裝起來
chart_df = pd.DataFrame({
    "month": df[time_col].astype(str).tolist() * 2,  # 使用自動抓取的時間欄位
    "value": df["消費者物價-指數"].tolist() + df["基本工資（金額）-時薪"].tolist(),
    "size": df["工業及服務業平均月薪資（元）"].tolist() + df["基本工資（金額）-月薪"].tolist(),
    "series": ["消費者物價-指數"] * len(df) + ["基本工資（金額）-時薪"] * len(df)
})

st.scatter_chart(
    chart_df, 
    x="month", 
    y="value",
    size="size", 
    color="series"
)