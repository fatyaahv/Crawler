import argparse
import os
import re
import time
from collections import defaultdict
from itertools import zip_longest
from urllib.parse import urlparse

import pandas as pd
import pdfplumber
from PyPDF2 import PdfReader
from urlextract import URLExtract

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import UnexpectedAlertPresentException
from selenium.webdriver.support.ui import Select
from webdriver_manager.chrome import ChromeDriverManager

from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors


# -----------------------------
# IOC Sanitization
# -----------------------------
def sanitize_ioc(ioc: str) -> str:
    ioc = ioc.replace("\n", "").replace("\r", "").strip()
    ioc = re.sub(r"^(hxxps?):\/\/?", lambda m: "https://" if m.group(1).endswith("s") else "http://", ioc, flags=re.IGNORECASE)
    ioc = re.sub(r"^(hxxps?):", lambda m: "https:" if m.group(1).endswith("s") else "http:", ioc, flags=re.IGNORECASE)
    ioc = re.sub(r"(\[\.]|\(\.\)|\{\.\}|\[dot\]|\(dot\)|\{dot\})", ".", ioc, flags=re.IGNORECASE)
    ioc = re.sub(r"(\[at\]|\(at\)|\{at\})", "@", ioc, flags=re.IGNORECASE)
    ioc = re.sub(r"[\[\]\{\}\(\)]", "", ioc)
    ioc = re.sub(r"\.{2,}", ".", ioc)
    return ioc.strip(".").strip()


# -----------------------------
# Regex patterns for IOCs
# -----------------------------
RE_MD5 = re.compile(r"\b[a-fA-F0-9]{32}\b")
RE_SHA1 = re.compile(r"\b[a-fA-F0-9]{40}\b")
RE_SHA256 = re.compile(r"\b[a-fA-F0-9]{64}\b")
RE_IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
RE_URL = re.compile(r"\bhttps?://[^\s<>'\")\]]+")
RE_DOMAIN = re.compile(r"\b(?:(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)\.)+[A-Za-z]{2,63}\b")


# -----------------------------
# PDF text extraction
# -----------------------------
def read_pdf_text(path: str) -> str:
    text = ""
    try:
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                t = page.extract_text() or ""
                if t:
                    text += t + "\n"
    except Exception:
        pass
    if not text:
        try:
            reader = PdfReader(path)
            for page in reader.pages:
                t = page.extract_text() or ""
                if t:
                    text += t + "\n"
        except Exception:
            pass
    return text


# -----------------------------
# IOC extraction from text
# -----------------------------
def extract_iocs_from_text(text: str):
    out = {"md5": set(), "sha1": set(), "sha256": set(), "ip": set(), "url": set(), "domain": set()}

    out["md5"].update(m.lower() for m in RE_MD5.findall(text))
    out["sha1"].update(m.lower() for m in RE_SHA1.findall(text))
    out["sha256"].update(m.lower() for m in RE_SHA256.findall(text))
    out["ip"].update(RE_IPV4.findall(text))

    urls = {u.strip().rstrip(".,;:") for u in RE_URL.findall(text)}
    out["url"].update(u.lower() for u in urls)

    domains = set(m.group(0).lower() for m in RE_DOMAIN.finditer(text))
    for u in urls:
        try:
            host = urlparse(u).hostname
            if host and RE_DOMAIN.search(host):
                domains.add(host.lower())
        except Exception:
            pass
    out["domain"].update(domains)
    return out


# -----------------------------
# Extract IOCs from PDFs
# -----------------------------
def extract_iocs_from_pdfs(pdf_paths):
    index = defaultdict(set)
    for path in pdf_paths:
        raw_text = read_pdf_text(path)
        if not raw_text:
            continue
        text = sanitize_ioc(raw_text)
        iocs = extract_iocs_from_text(text)
        src = os.path.basename(path)
        for t, values in iocs.items():
            for v in values:
                index[(t, v)].add(src)

    rows = []
    for (t, v), sources in index.items():
        rows.append({"type": t, "value": v, "sources": ", ".join(sorted(sources))})
    df_long = pd.DataFrame(rows).sort_values(["type", "value"]).reset_index(drop=True)
    return df_long


# -----------------------------
# Vendor Site Configurations
# -----------------------------
CHECKERS = [
    {
        "name": "mcafee",
        "url": "https://sitelookup.mcafee.com/",
        "input": {"by": By.NAME, "value": "url"},
        "button": {"by": By.XPATH, "value": "//input[@type='submit' and @value='Check URL']"},
        "wait": 5,
        "result": {"type": "table", "table_index": 1, "row_idx": 1, "cell_map": {"url": 1, "status": 2, "categorization": 3, "trust": 4}},
    },
    {
        "name": "trendmicro",
        "url": "https://global.sitesafety.trendmicro.com/result.php",
        "input": {"by": By.NAME, "value": "urlname"},
        "button": {"by": By.CSS_SELECTOR, "value": "input[type='submit']"},
        "wait": 5,
        "result": {"type": "trendmicro"},
    },
    {
        "name": "trellix",
        "url": "https://trustedsource.org/en/feedback/url?action=checksingle",
        "input": {"by": By.NAME, "value": "url"},
        "button": {"by": By.XPATH, "value": "//input[@type='submit' and @value='Check URL']"},
        "wait": 7,
        "result": {"type": "table", "table_index": 1, "row_idx": 1, "cell_map": {"url": 1, "status": 2, "categorization": 3, "trust": 4}},
    },
    {"name": "symantec", "url": "https://sitereview.symantec.com/#/"},
]


def universal_ioc_check(ioc, driver):
    results = {}
    for checker in CHECKERS:
        site_name = checker["name"]

        if site_name == "symantec":
            print(f"\n--- SYMANTEC MANUAL CHECK ---")
            print(f"IOC: {ioc}")
            print(f"Manually check here: {checker['url']}")
            kategori = input("Category: ")
            risk = input("Risk: ")
            results[site_name] = {"category": kategori, "risk": risk}
            continue

        driver.get(checker["url"])
        time.sleep(3)

        if checker["name"] == "trellix":
            try:
                select_elem = driver.find_element(By.NAME, "product")
                select = Select(select_elem)
                select.select_by_visible_text("Trellix Endpoint Security Web Control")
                time.sleep(1)
            except Exception:
                pass

        try:
            search_box = driver.find_element(checker["input"]["by"], checker["input"]["value"])
            search_box.clear()
            search_box.send_keys(ioc)
            check_btn = driver.find_element(checker["button"]["by"], checker["button"]["value"])
            check_btn.click()
            time.sleep(checker["wait"])

            if checker["result"]["type"] == "trendmicro":
                result_row = {}
                try:
                    result_row["status"] = driver.find_element(By.CSS_SELECTOR, ".labeltitleresult").text.strip()
                except Exception as e:
                    result_row["status"] = f"error: {e}"
                try:
                    categories = driver.find_elements(By.CSS_SELECTOR, ".labeltitlesmallresult")
                    result_row["categories"] = ", ".join([c.text.strip() for c in categories if c.text.strip()])
                except Exception as e:
                    result_row["categories"] = f"error: {e}"
                results[site_name] = result_row

            elif checker["result"]["type"] == "table":
                tables = driver.find_elements(By.TAG_NAME, "table")
                result_row = {}
                try:
                    if len(tables) > checker["result"]["table_index"]:
                        rows = tables[checker["result"]["table_index"]].find_elements(By.TAG_NAME, "tr")
                        for row_idx, row in enumerate(rows):
                            cells = row.find_elements(By.TAG_NAME, "td")
                            if row_idx == checker["result"]["row_idx"]:
                                for key, idx in checker["result"]["cell_map"].items():
                                    if idx < len(cells):
                                        result_row[key] = cells[idx].text.strip()
                                break
                except Exception as e:
                    result_row = {"error": str(e)}
                results[site_name] = result_row

        except UnexpectedAlertPresentException as e:
            print(f"[{site_name}] Unexpected alert: {e}")
            results[site_name] = {"error": "Alert/timeout"}
        except Exception as e:
            results[site_name] = {"error": str(e)}

        time.sleep(2)

    return results


# -----------------------------
# Report Writing
# -----------------------------
def write_results_to_pdf(df, output_path):
    doc = SimpleDocTemplate(output_path, pagesize=letter)
    styles = getSampleStyleSheet()
    elems = [Paragraph("IOC Checker Report", styles["Title"]), Spacer(1, 12)]

    header = [Paragraph(col, styles["Heading4"]) for col in df.columns]
    data = [header]

    for _, row in df.iterrows():
        row_cells = []
        for col in df.columns:
            cell = row[col]
            if isinstance(cell, dict):
                lines = []
                if col in ("mcafee", "trellix"):
                    if cell.get("status"): lines.append(f"Status: {cell['status']}")
                    if cell.get("categorization"): lines.append(f"Categorization: {cell['categorization']}")
                    if cell.get("trust"): lines.append(f"Trust: {cell['trust']}")
                elif col == "trendmicro":
                    if cell.get("status"): lines.append(f"Status: {cell['status']}")
                    if cell.get("categories"): lines.append(f"Categories: {cell['categories']}")
                elif col == "symantec":
                    if cell.get("category"): lines.append(f"Category: {cell['category']}")
                    if cell.get("risk"): lines.append(f"Risk: {cell['risk']}")
                row_cells.append(Paragraph("\n".join(lines), styles["Normal"]))
            else:
                row_cells.append(Paragraph(str(cell), styles["Normal"]))
        data.append(row_cells)

    table = Table(data, repeatRows=1, colWidths=[80, 100, 100, 100, 100])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#d3d3d3")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("ALIGN", (0, 0), (-1, -1), "LEFT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
    ]))
    elems.append(table)
    doc.build(elems)


# -----------------------------
# Main
# -----------------------------
def main():
    parser = argparse.ArgumentParser(description="IOC Pipeline: Extract from PDFs and run vendor reputation checks")
    parser.add_argument("--pdf-dir", default="", help="Folder with PDF files")
    parser.add_argument("--files", nargs="*", default=[], help="Explicit PDF file paths")
    parser.add_argument("--out-dir", default="output", help="Where to save results")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    # Step 1: Extract IOCs
    pdf_paths = []
    if args.pdf_dir:
        pdf_paths.extend([os.path.join(args.pdf_dir, f) for f in os.listdir(args.pdf_dir) if f.lower().endswith(".pdf")])
    pdf_paths.extend([f for f in args.files if f.lower().endswith(".pdf")])

    df_iocs = extract_iocs_from_pdfs(pdf_paths)
    print(f"[+] Extracted {len(df_iocs)} unique IOCs")

    # Step 2: Run Selenium checks
    options = Options()
    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)

    all_results = []
    for ioc in df_iocs["value"].dropna().tolist():
        print(f"Checking: {ioc}")
        res = universal_ioc_check(ioc, driver)
        all_results.append({"ioc": ioc, **res})

    driver.quit()

    df_results = pd.DataFrame(all_results)
    csv_path = os.path.join(args.out_dir, "ioc_results.csv")
    pdf_path = os.path.join(args.out_dir, "ioc_results.pdf")

    df_results.to_csv(csv_path, index=False)
    write_results_to_pdf(df_results, pdf_path)

    print(f"[+] Results saved: {csv_path}, {pdf_path}")


if __name__ == "__main__":
    main()
