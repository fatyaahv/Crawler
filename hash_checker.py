"""
Bu şu an hiçbir anlam ifade etmiyor. Bir deneme yapmıştım. Projeyle alaksı yok.
"""


import requests

API_KEY = "5a059f9b18937e4f2c85320ed8e011bdc25ef0d2c22791e9"

hash_list = [
    "82ecfe0ada6f7c0cea78bca2e8234241f1a1b8670b5b970df5e2ee255c3a56ef",
    "0d992762c69d624a1f14a8a230f8a7d36d190b49e787fd146e9010e943c5ef78",
    "ffd69146c5b02305ac74c514cab28d5211a473a6c28d7366732fdc4797425288"
]

headers = {
    "Auth-Key": API_KEY,
    "Content-Type": "application/json"
}

for h in hash_list:
    # 2) JSON gövdesinde sadece query ve hash olmalı
    data = {
        "query": "search_hash",
        "hash": h
    }

    response = requests.post(
        "https://threatfox-api.abuse.ch/api/v1/",
        json=data,
        headers=headers
    )

    try:
        result = response.json()
        print(f"--- {h} ---\nYANIT:\n{result}\n")  # <--- YANITI EKRANA YAZDIR!
        if result["query_status"] == "ok" and result["data"]:
            for ioc in result["data"]:
                print(f"  ➤ Malware: {ioc['malware']}")
                print(f"  ➤ Confidence: {ioc['confidence_level']}")
                print(f"  ➤ Tags: {ioc['tags']}")
                print(f"  ➤ First Seen: {ioc['first_seen']}")
        else:
            print(f"{h} - ThreatFox'da yok veya zararsız.")
    except Exception as e:
        print(f"{h} - API veya bağlantı hatası: {e}")






