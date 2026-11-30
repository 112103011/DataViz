import pandas as pd
import streamlit as st

raw = pd.read_csv(
    "各機場旅客人數─按機場分.csv", encoding="utf-8-sig", skiprows=4, header=None
)
df = raw[[0, 2]].copy()
df.columns = ["日期", "總計"]

m = df["日期"].astype(str).str.extract(r"^(\d{3})年(\d{2})月$")
df["年份"] = (pd.to_numeric(m[0]) + 1911).astype("Int64").astype(str)
df["月份"] = pd.to_numeric(m[1])
df = df.dropna(subset=["月份"]).copy()
df["月份"] = df["月份"].astype(int)
df["總計"] = pd.to_numeric(df["總計"], errors="coerce") / 10000

years = ["2019", "2023", "2024", "2025", "2026"]
df = df.pivot(index="月份", columns="年份", values="總計")[years].reset_index()

print(df)
colors = ["gray", "green", "blue", "orange", "red"]

st.line_chart(df, y=years, x="月份", color=colors)