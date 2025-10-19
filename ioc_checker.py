import pdfplumber
import pandas as pd
import re
from urlextract import URLExtract

def sanitize_ioc(ioc: str) -> str:
    # Hücre içindeki satır sonlarını temizle
    ioc = ioc.replace('\n', '').replace('\r', '')
    ioc = ioc.strip()
    ioc = re.sub(
        r'^(hxxps?):\/\/?',
        lambda m: 'https://' if m.group(1).endswith('s') else 'http://',
        ioc, flags=re.IGNORECASE
    )
    ioc = re.sub(
        r'^(hxxps?):',
        lambda m: 'https:' if m.group(1).endswith('s') else 'http:',
        ioc, flags=re.IGNORECASE
    )
    ioc = re.sub(
        r'(\[\.]|\(\.\)|\{\.\}|\[dot\]|\(dot\)|\{dot\})',
        '.', ioc, flags=re.IGNORECASE
    )
    ioc = re.sub(r'(\[at\]|\(at\)|\{at\})', '@', ioc, flags=re.IGNORECASE)
    ioc = re.sub(r'[\[\]\{\}\(\)]', '', ioc)
    ioc = re.sub(r'\.{2,}', '.', ioc)
    ioc = ioc.strip('.').strip()
    return ioc

def extract_iocs_from_pdf(pdf_path: str) -> pd.DataFrame:
    """
    PDF'i oku, her hücredeki Indicator/SHA256 Hash kolonundaki metni önce
    satır sonu bölünmelerinden arındır, sonra sanitize_ioc ile temizle.
    Ardından URLExtract kütüphanesiyle gerçek URL'leri çıkart ve bunları da
    tek satır haline getir.
    """

    iocs = []
    all_indicators = []

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                header = table[0]
                for row in table[1:]:
                    row_dict = dict(zip(header, row))

                    raw = row_dict.get('Indicator') or row_dict.get('SHA256 Hash')
                    if not raw:
                        continue
                    raw = raw.replace('\n', '').replace('\r', '').strip()

                    ioc_type = (
                        row_dict.get('Indicator Type')
                        or ('Hash' if row_dict.get('SHA256 Hash') else None)
                    )

                    clean = sanitize_ioc(raw)
                    all_indicators.append(clean)
                    iocs.append({
                        'ioc': clean,
                        'type': ioc_type,
                        'desc': row_dict.get('Description', ''),
                        'first_seen': row_dict.get('First Seen', '')
                    })

    text = "\n".join(all_indicators)
    extractor = URLExtract()
    urls = extractor.find_urls(text)

    not_url_iocs = [item for item in iocs if not extractor.has_urls(item['ioc'])]

    def clean_url(u: str) -> str:
        return u.replace('\n', '').replace('\r', '').replace(' ', '')

    result_iocs = []
    for u in urls:
        result_iocs.append({
            'ioc': clean_url(u),
            'type': 'URL',
            'desc': '',
            'first_seen': ''
        })
    result_iocs.extend(not_url_iocs)

    return pd.DataFrame(result_iocs)


if __name__ == "__main__":
    df = extract_iocs_from_pdf("IndicatorOfCompromises1.pdf")

    # Tüm IOC'leri 'ioc' kolonundan al
    ioc_list = df["ioc"].dropna().tolist()


    # Dosyaya yaz
    with open("extracted_iocs.txt", "w", encoding="utf-8") as f:
        for ioc in ioc_list:
            f.write(ioc + "\n")

    print("IOC'ler 'extracted_iocs.txt' dosyasına kaydedildi.")

