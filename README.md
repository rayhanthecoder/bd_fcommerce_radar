# 🎯 BD-FCommerce Intelligence Radar

বাংলাদেশের ই-কমার্স ও ড্রপশিপিং ব্যবসায়ীদের জন্য **স্বয়ংক্রিয় Product Discovery ও Market Intelligence** সিস্টেম।

---

## ✅ কী কী করতে পারে

| Feature | Status |
|---|---|
| Facebook Ad Library scraping (GraphQL interception) | ✅ |
| YouTube Ads scraping (Google Ads Transparency) | ✅ |
| Landing page data extraction (Shopify / WooCommerce / Schema / Regex) | ✅ |
| Daraz — price, rating, customer reviews | ✅ |
| Rokomari — price, rating, customer reviews | ✅ |
| Bikroy — market saturation (listing count) | ✅ |
| Facebook comment NLP (purchase / curiosity / negative / spam) | ✅ |
| Marketplace review quality analysis + RTO risk alert | ✅ |
| Validation Score (0–100) with 5 signals | ✅ |
| Streamlit dashboard (Launch / Risky / Saturated / RTO tab) | ✅ |
| 100% local — no paid API | ✅ |
| Anti-ban (network interception, stealth browser, human scroll) | ✅ |

---

## 🖥️ System Requirements

- Python **3.10+**
- PostgreSQL **14+**
- [Ollama](https://ollama.com/) (local AI)
- RAM: minimum **8 GB** (Llama 3 model চালানোর জন্য)
- OS: Windows 10/11, macOS, Ubuntu 20.04+

---

## 📦 Installation — Step by Step

### Step 1: PostgreSQL Setup

```bash
# Ubuntu/Debian
sudo apt install postgresql postgresql-contrib

# macOS (Homebrew)
brew install postgresql@14

# Windows: https://www.postgresql.org/download/windows/ থেকে installer নামান
```

Database তৈরি করুন:
```sql
psql -U postgres
CREATE DATABASE fcommerce_radar;
\q
```

Schema apply করুন:
```bash
psql -U postgres -d fcommerce_radar -f database/schema.sql
```

### Step 2: Ollama + Llama 3 Setup

```bash
# Ollama install করুন: https://ollama.com/download

# Llama 3 model নামান (একবারই করতে হবে, ~4.7 GB)
ollama pull llama3

# Ollama চালু আছে কিনা চেক করুন
ollama list
```

### Step 3: Python Environment

```bash
# Project folder-এ যান
cd bd_fcommerce_radar

# Virtual environment তৈরি করুন
python -m venv venv

# Activate করুন
# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate

# Dependencies install করুন
pip install -r requirements.txt

# Playwright browsers install করুন (একবারই)
playwright install chromium
playwright install-deps chromium
```

### Step 4: Environment Configuration

```bash
# .env.example copy করুন
cp .env.example .env

# .env ফাইল edit করুন
nano .env   # বা যেকোনো text editor দিয়ে
```

`.env` ফাইলে নিজের password দিন:
```
DB_PASSWORD=your_postgresql_password
```

---

## 🚀 প্রজেক্ট চালানো

### Pipeline চালানো

```bash
# Basic — Facebook only
python main.py --keyword "পাঞ্জাবি" --limit 20

# YouTube ads সহ
python main.py --keyword "গ্যাজেট" --limit 15 --youtube

# Force re-run (আজকে আগে run করা থাকলেও)
python main.py --keyword "পাঞ্জাবি" --force

# বই/স্টেশনারি নিশ (Rokomari বেশি relevant)
python main.py --keyword "ডায়েরি" --limit 10 --youtube
```

### Dashboard চালানো

```bash
# আলাদা terminal-এ
streamlit run dashboard/app.py
```

Browser-এ যান: **http://localhost:8501**

---

## 📁 Project Structure

```
bd_fcommerce_radar/
├── main.py                          # Main pipeline entry point
├── config.py                        # সব configuration
├── requirements.txt
├── .env.example                     # Environment variables template
│
├── scrapers/
│   ├── base_scraper.py              # Playwright Stealth base class
│   ├── facebook_ads.py              # FB Ad Library (GraphQL interception)
│   ├── youtube_ads.py               # Google Ads Transparency (NEW)
│   └── comment_scraper.py           # Facebook post comments
│
├── processors/
│   ├── landing_page.py              # 4-level waterfall extractor
│   ├── market_validator.py          # Daraz + Rokomari + Bikroy (UPDATED)
│   └── ad_intelligence.py           # Longevity & copy analysis
│
├── ai/
│   ├── nlp_classifier.py            # Banglish intent classifier
│   ├── review_analyzer.py           # Marketplace review QC + RTO (NEW)
│   └── scoring_engine.py            # 5-signal validation score (UPDATED)
│
├── database/
│   ├── schema.sql                   # PostgreSQL schema (UPDATED)
│   └── models.py                    # SQLAlchemy ORM (UPDATED)
│
├── dashboard/
│   └── app.py                       # Streamlit dashboard (UPDATED)
│
├── utils/
│   └── retry.py                     # Exponential backoff decorator
│
└── logs/                            # Auto-created, daily rotation
```

---

## 🔍 Scoring System

5টি signal থেকে **0–100** Validation Score তৈরি হয়:

| Signal | Weight | কী দেখে |
|---|---|---|
| Ad Longevity | 25% | FB/YT ad কতদিন চলছে (log-scale) |
| Intent | 25% | purchase% × 0.7 + curiosity% × 0.2 − negative% × 0.5 |
| Price Margin | 20% | Landing price vs Daraz avg price |
| Saturation | 15% | Bikroy listing count (বেশি = খারাপ) |
| Review Quality | 15% | Daraz + Rokomari review NLP score |

### Category:
- 🟢 **Launch Worthy**: Score ≥ 62 এবং negative% < 20% এবং RTO risk ≠ high
- 🟡 **Risky**: Score কম অথবা RTO risk high
- 🔴 **Saturated**: Bikroy listings > 400

### RTO Risk:
- 🚨 **High**: 40%+ review-এ "fake", "নকল", "scam" বা এই ধরনের কথা
- ⚠️ **Medium**: 25%+ negative review
- ✅ **Low**: বেশিরভাগ positive review

---

## ⚙️ Troubleshooting

### ১. Facebook Ads: 0 results আসছে

```bash
# HEADLESS=false করে দেখুন — browser দেখতে পাবেন
# .env-এ:
HEADLESS=false
```
Facebook login করে আবার try করুন। কখনো কখনো login ছাড়া Ad Library block করে।

### ২. Ollama connect error

```bash
# Ollama চালু আছে কিনা:
ollama serve

# আলাদা terminal-এ:
python main.py --keyword "টেস্ট"
```
Ollama না থাকলে rule-based classifier দিয়ে কাজ চলবে (কম accurate)।

### ৩. PostgreSQL connection error

```bash
# PostgreSQL চালু আছে কিনা:
# Ubuntu:
sudo systemctl start postgresql
# macOS:
brew services start postgresql@14
# Windows: Services থেকে PostgreSQL start করুন
```

### ৪. Playwright browser error

```bash
playwright install chromium
playwright install-deps chromium
```

### ৫. Rokomari বা Daraz কিছু দিচ্ছে না

এটা স্বাভাবিক — website structure বদলালে scraper কাজ নাও করতে পারে।
`HEADLESS=false` করে দেখুন কী হচ্ছে। Rule-based fallback আছে তাই pipeline থামবে না।

---

## 📝 Example Run Output

```
============================================================
Validation Score   : 74.3 / 100
  Ad longevity     : 81.2 / 100
  Intent           : 68.5 / 100
  Price margin     : 85.0 / 100
  Saturation       : 65.0 / 100
  Review quality   : 72.1 / 100
  RTO Risk         : ✅ LOW
  → Category       : ✅ LAUNCH_WORTHY

  Keyword          : পাঞ্জাবি
  FB Ads analyzed  : 20
  YT Ads analyzed  : 8
  Avg days active  : 38
  Landing prices   : 14 found
  Comments analyzed: 156
  Purchase intent  : 41.2%
  Negative intent  : 8.3%
  Daraz avg price  : ৳1250
  Rokomari price   : N/A
  Bikroy listings  : 87
  Review quality   : 72.1/100

  ✅ LOW RTO RISK — Daraz reviews mostly positive।
============================================================
```

---

## 🔒 Privacy & Legal

- এই সিস্টেম শুধু **publicly available** ad data collect করে।
- কোনো personal data store করা হয় না।
- Facebook/Google-এর Terms of Service মেনে চলুন।
- Commercial use-এর আগে legal advice নিন।
