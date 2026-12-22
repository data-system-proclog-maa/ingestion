import duckdb
import os
import pandas as pd
from core.config import dailyConfig
from core.transform_utils import init_duckdb_view, fetch_normalization_df, register_silver_macros

def transform_tl_silver(raw_path):
    """
    Transforms Transfer List (TL) data using DuckDB.
    Calculates lead_time and shipped_ontime markers.
    """
    # Initialize DuckDB
    con = duckdb.connect()

    # Load TL data
    print(f"Reading TL data from {raw_path}...")
    if not init_duckdb_view(con, raw_path, 'df_tl'):
        con.close()
        return None

    # Register SQL macros (parse_excel_date, etc.)
    register_silver_macros(con)

    # Fetch Normalisasi Google Sheet
    print("Fetching TL Normalisasi from Google Sheets...")
    url = dailyConfig.URL_TL_NORMALISASI
    fetch_normalization_df(con, url, 'df_tl_norm', ['TL Number', 'remarks'])

    # ETA comes from Excel as an Excel serial date (e.g. 46337.5) or a text
    # date, and blanks can arrive as empty strings. Power BI expects a DATE.
    # Normalize it to a real DATE with blanks -> NULL.
    tl_cols = [c[0] for c in con.execute("DESCRIBE df_tl").fetchall()]
    eta_col = next((c for c in tl_cols if c.lower() == "eta"), None)
    if eta_col:
        base_select = (
            f't.* EXCLUDE ("{eta_col}"), '
            f'parse_excel_date(t."{eta_col}") AS "{eta_col}"'
        )
    else:
        base_select = "t.*"

    query = rf"""
    SELECT 
        {base_select},
        -- Calculate lead_time: difference in days between Shipped Date and Received Date
        -- Returns NULL if either date is missing/empty
        CASE 
            WHEN t.Shipped_Date IS NULL OR t.Received_Date IS NULL 
                 OR trim(cast(t.Shipped_Date AS VARCHAR)) = '' 
                 OR trim(cast(t.Received_Date AS VARCHAR)) = '' THEN NULL
            ELSE date_diff('day', parse_excel_date(t.Shipped_Date), parse_excel_date(t.Received_Date))
        END AS lead_time,

        -- Calculate shipped_ontime marker: 1 if TL is in normalization override list,
        -- else 1 if lead_time <= 6 (for all destination location) and <=8 (for MMS Ranoomeeto), else 0. NULL if lead_time is NULL.
        CASE 
            WHEN n."TL Number" IS NOT NULL THEN 1
            WHEN (
                CASE 
                    WHEN t.Shipped_Date IS NULL OR t.Received_Date IS NULL 
                         OR trim(cast(t.Shipped_Date AS VARCHAR)) = '' 
                         OR trim(cast(t.Received_Date AS VARCHAR)) = '' THEN NULL
                    ELSE date_diff('day', parse_excel_date(t.Shipped_Date), parse_excel_date(t.Received_Date))
                END
            ) IS NULL THEN NULL
            WHEN (
                CASE 
                    WHEN t.Shipped_Date IS NULL OR t.Received_Date IS NULL 
                         OR trim(cast(t.Shipped_Date AS VARCHAR)) = '' 
                         OR trim(cast(t.Received_Date AS VARCHAR)) = '' THEN NULL
                    ELSE date_diff('day', parse_excel_date(t.Shipped_Date), parse_excel_date(t.Received_Date))
                END
            ) <= 6 THEN 1
            WHEN t."To" = 'MMS Ranoomeeto' AND (
                CASE 
                    WHEN t.Shipped_Date IS NULL OR t.Received_Date IS NULL 
                         OR trim(cast(t.Shipped_Date AS VARCHAR)) = '' 
                         OR trim(cast(t.Received_Date AS VARCHAR)) = '' THEN NULL
                    ELSE date_diff('day', parse_excel_date(t.Shipped_Date), parse_excel_date(t.Received_Date))
                END
            ) <= 8 THEN 1
            ELSE 0
        END AS shipped_ontime

    FROM df_tl t
    LEFT JOIN df_tl_norm n ON trim(cast(t.Transfer_Number AS VARCHAR)) = trim(cast(n."TL Number" AS VARCHAR))
    """

    print("Running DuckDB Silver transformations for TL...")
    silver_df = con.query(query).df()
    con.close()

    return silver_df

if __name__ == "__main__":
    tl_file = os.path.join("downloads", "Transfer List.parquet")
    if not os.path.exists(tl_file):
        tl_file = os.path.join("downloads", "Transfer List.xlsx")
    result = transform_tl_silver(tl_file)
    if result is not None:
        print("\nPreview of TL Silver Data (First 5 rows):")
        cols = ['Transfer_Number', 'Shipped_Date', 'Received_Date', 'lead_time', 'shipped_ontime']
        cols = [c for c in cols if c in result.columns]
        print(result[cols].head())
