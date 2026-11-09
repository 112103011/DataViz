import pandas as pd
import streamlit as st

df = pd.DataFrame(
    {
        "year": ["2020", "2021", "2022", "2023", "2024"] * 2,
        "series":["a"] * 5 + ["b"] * 5,
        "value": [1, 2, 3, 4, 5,
                  5, 3, 6, 2, 7],
        "size":[ 30,60,100,150,220,
                 250,180,120,80,40]
    }
)

# colors = ["red", "blue"]

st.scatter_chart(df, 
                 x="year", 
                 y="value",
                 size = "size", 
                 color="series"
)