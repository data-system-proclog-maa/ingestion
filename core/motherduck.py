import os
import pandas as pd
import duckdb

def load_dataframe_to_motherduck(con, df, table_name):
    """
    Core function to load a dataframe to MotherDuck.
    Equivalent to load_dataframe_to_bq and load_dataframe_to_postgres.
    """
    # clean columns (standardize for motherduck - lowercase_snake_case)
    clean_cols = {
        col: col.replace(" ", "_").replace("/", "_").replace("-", "_").replace("%", "pct").lower()
        for col in df.columns
    }
    df = df.rename(columns=clean_cols)

    db_name = os.getenv("MD_DATABASE")
    schema_name = os.getenv("MD_SCHEMA")

    print(f"Syncing to MotherDuck table: {db_name}.{schema_name}.{table_name}...")
    try:
        # Ensure schema exists in the specified database
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {db_name}.{schema_name}")
        # DuckDB can register and query pandas DataFrames directly in SQL
        con.execute(f"CREATE OR REPLACE TABLE {db_name}.{schema_name}.{table_name} AS SELECT * FROM df")
        print(f"Successfully loaded {len(df)} rows to MotherDuck table {db_name}.{schema_name}.{table_name}")
    except Exception as e:
        print(f"Failed to load data to MotherDuck: {e}")
        raise e

def upload_to_motherduck(con, file_path, table_name):
    """
    Wrapper for Excel and Parquet files.
    """
    print(f"reading data from {file_path}")
    if file_path.endswith('.parquet'):
        df = pd.read_parquet(file_path)
    else:
        df = pd.read_excel(file_path)
    load_dataframe_to_motherduck(con, df, table_name)

def upload_df_to_motherduck(df, table_name):
    """
    Directly uploads a pandas DataFrame to MotherDuck by opening its own connection.
    Does not require passing an active connection object.
    """
    token = os.getenv("MD_TOKEN")
    if not token:
        raise ValueError("MD_TOKEN is not found in .env")
        
    db_name = os.getenv("MD_DATABASE")
    con = duckdb.connect(f"md:{db_name}?motherduck_token={token}")
    try:
        load_dataframe_to_motherduck(con, df, table_name)
    finally:
        con.close()


def dedupe_po_processed(table_name: str = "po_processed") -> int:
    """
    Post-load cleanup: removes duplicate uuid rows from the MotherDuck table,
    keeping one row per uuid. Opens its own connection, like upload_df_to_motherduck.
    """
    token = os.getenv("MD_TOKEN")
    if not token:
        raise ValueError("MD_TOKEN is not found in .env")

    db_name = os.getenv("MD_DATABASE")
    schema_name = os.getenv("MD_SCHEMA")
    if not db_name or not schema_name:
        raise ValueError("MD_DATABASE / MD_SCHEMA are not set in .env")

    target = f"{db_name}.{schema_name}.{table_name}"

    con = duckdb.connect(f"md:{db_name}?motherduck_token={token}")
    try:
        # Check how many duplicate rows exist
        dup_count = con.execute(f"""
            SELECT COUNT(*)
            FROM (
                SELECT uuid
                FROM {target}
                GROUP BY uuid
                HAVING COUNT(*) > 1
            );
        """).fetchone()[0]
        print(f"Number of UUIDs with duplicates: {dup_count}")
        if dup_count == 0:
            return 0

        # Deduplicate by creating or replacing the table keeping only 1 row per uuid
        print(f"Deduplicating {target}...")
        con.execute(f"""
            CREATE OR REPLACE TABLE {target} AS
            SELECT * EXCLUDE (row_num)
            FROM (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY uuid) AS row_num
                FROM {target}
            )
            WHERE row_num = 1;
        """)
        print(f"Deduplicated {target}: {dup_count} uuid(s) had duplicates.")
        return dup_count
    finally:
        con.close()
