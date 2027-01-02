import streamlit as st
import pandas as pd
import requests
import re
import math
import time
import hashlib
def _safe_minute(val, default=45):
    """Parse a match minute safely — handles ?, empty, None, 45+2, etc."""
    try:
        s = str(val).replace("'","").strip()
        # "45+2" → 47, "90+4" → 94
        if "+" in s:
            parts = s.split("+")
            return int(parts[0]) + int(parts[1])
        s = s.split()[0]
        return int(s) if s and s[0].isdigit() else default
    except:
        return default

def calc_live_minute(m):
    """
    football-data.org maç nesnesinden gerçek oyun dakikasını hesapla.
    utcDate UTC'dir. Devre arası ~15dk. Stopaj hesaba katılmaz.
    """
    import datetime as _dt

    status = m.get("status", "")
    if status == "PAUSED":
        return 45
    if m.get("_minute"):  # sağlayıcının bildirdiği gerçek dakika
        return max(1, min(90, int(m["_minute"])))

    utc_str = m.get("utcDate", "")
    if not utc_str:
        return 45

    try:
        clean = utc_str.rstrip("Z").replace("T", " ")[:19]
        start = _dt.datetime.strptime(clean, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return 45

    now     = _dt.datetime.utcnow()
    elapsed = max(0, int((now - start).total_seconds() / 60))

    if elapsed <= 45:
        return max(1, elapsed)          # 1Y: 1–45
    elif elapsed <= 50 and status == "IN_PLAY":
        return elapsed                  # 1Y uzatma (45+1..45+5) — hâlâ oynanıyor, 45'te donmasın
    elif elapsed <= 65:
        return 45                       # Devre arası (~15dk mola)
    else:
        minute = elapsed - 15           # 2Y: devre arası 15dk
        return max(46, min(90, minute))


from datetime import date

st.set_page_config(page_title="BetAnalyst Pro", page_icon="⚽",
                   layout="wide", initial_sidebar_state="auto")

# Kartlar koyu zeminli; açık temada yazılar okunmuyordu. Tema bir kez ayarlanır, sayfa yenilenir.
_THEME = {"theme.base": "dark", "theme.primaryColor": "#00c48c", "theme.backgroundColor": "#0b1220",
          "theme.secondaryBackgroundColor": "#14203a", "theme.textColor": "#e6edf5"}
if st.get_option("theme.base") != "dark":
    try:
        from streamlit import config as _st_config
        for _k, _v in _THEME.items():
            _st_config.set_option(_k, _v)
    except Exception:
        pass
    else:
        if st.get_option("theme.base") == "dark":
            st.rerun()

import os

# Yerelde .env varsa yükle; Streamlit Cloud'da st.secrets kullanılabilir.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv kurulu değilse ortam değişkenleri / Streamlit Secrets kullanılır.

_SECRET_LOAD_ERROR = None
_SECRET_STATUS = {}

# API anahtarları kaynak koduna gömülmez. Streamlit Cloud → Manage app → Settings → Secrets
# veya ortam değişkenleri üzerinden eklenmelidir. Sohbette/kodda açığa çıkan anahtarları yenileyin.
_EMBEDDED_KEY_FALLBACKS = {}  # Güvenlik: API anahtarları kaynak koduna gömülmez.


def _is_placeholder_secret(value):
    """Tanıdık örnek değerleri gerçek kimlik bilgisi gibi kabul etme."""
    if value is None:
        return True
    text = str(value).strip()
    if not text:
        return True
    upper = text.upper()
    placeholder_markers = (
        "YOUR_ROTATED_", "YOUR_", "GERCEK_", "GERÇEK_", "REPLACE_ME",
        "PASTE_YOUR_", "INSERT_YOUR_", "CHANGE_ME", "<API_KEY>",
        "YOUR-", "CHANGEME",
    )
    return any(marker in upper for marker in placeholder_markers)


def _get_secret(name, env_fallback=None):
    """Önce Streamlit Secrets, sonra ortam değişkenlerini okur.

    Değerlerin kendisi loglanmaz veya ekrana yazılmaz. Durum bilgisi yalnızca
    anahtarın nereden yüklendiğini ya da neden kabul edilmediğini belirtir.
    """
    global _SECRET_LOAD_ERROR
    saw_placeholder = False
    saw_blank = False
    secrets_readable = True

    try:
        secrets_obj = st.secrets
        # Streamlit secrets isimleri case-sensitive'dir; beklenen adlar
        # (FD_KEY, GROQ_KEY vb.) aynen kullanılmalıdır.
        if name in secrets_obj:
            candidate = secrets_obj[name]
            if _is_placeholder_secret(candidate):
                saw_placeholder = True
            else:
                value = str(candidate).strip()
                if value:
                    _SECRET_STATUS[name] = "Streamlit Secrets içinden yüklendi"
                    return value
                saw_blank = True
    except Exception as exc:
        secrets_readable = False
        if _SECRET_LOAD_ERROR is None:
            # Sadece istisna sınıfı tutulur; mesajında hassas içerik olabilir.
            _SECRET_LOAD_ERROR = type(exc).__name__

    # Hem dokümante edilen env değişkeni adı hem de Secrets anahtar adı desteklenir.
    env_names = []
    if env_fallback:
        env_names.append(env_fallback)
    if name not in env_names:
        env_names.append(name)

    for env_name in env_names:
        candidate = os.environ.get(env_name)
        if candidate is None:
            continue
        if _is_placeholder_secret(candidate):
            if str(candidate).strip():
                saw_placeholder = True
            else:
                saw_blank = True
            continue
        value = str(candidate).strip()
        if value:
            _SECRET_STATUS[name] = f"ortam değişkeni {env_name} üzerinden yüklendi"
            return value
        saw_blank = True

    # Son çare: kaynak dosyada tanımlı API anahtarı yedekleri.
    # Streamlit Secrets veya ortam değişkenleri varsa öncelik onlardadır.
    fallback = _EMBEDDED_KEY_FALLBACKS.get(name)
    if fallback and not _is_placeholder_secret(fallback):
        _SECRET_STATUS[name] = (
            "kaynak dosyadaki yedek anahtardan yüklendi; güvenlik için yenileyin"
        )
        return str(fallback).strip()

    if saw_placeholder:
        _SECRET_STATUS[name] = "örnek yer tutucu değer girilmiş; gerçek anahtarla değiştir"
    elif not secrets_readable and not any(os.environ.get(k) for k in env_names):
        _SECRET_STATUS[name] = "Secrets okunamadı; TOML sözdizimini kontrol et"
    elif saw_blank:
        _SECRET_STATUS[name] = "değer boş; gerçek anahtar girilmemiş"
    else:
        _SECRET_STATUS[name] = "Secrets veya ortam değişkenlerinde bulunamadı"
    return ""


# API anahtarları yalnızca Streamlit Secrets veya ortam değişkenlerinden okunur.
# Anahtarları kaynak dosyasına yazmayın; .env dosyasını repoya eklemeyin.
FD_KEY               = _get_secret("FD_KEY", "FOOTBALL_DATA_KEY")
AF_KEY_DEFAULT       = _get_secret("AF_KEY", "API_FOOTBALL_KEY")
GROQ_KEY             = _get_secret("GROQ_KEY", "GROQ_API_KEY")
ODDS_API_KEY_DEFAULT = _get_secret("ODDS_API_KEY", "THE_ODDS_API_KEY")
API_NINJAS_KEY = _get_secret("API_NINJAS_KEY", "API_NINJAS_KEY")
HIGHLIGHTLY_KEY = _get_secret("HIGHLIGHTLY_KEY", "HIGHLIGHTLY_API_KEY")
RAPIDAPI_KEY = _get_secret("RAPIDAPI_KEY", "RAPIDAPI_KEY")

# `org_...` bir organizasyon kimliği biçimidir; Groq API isteğinde Bearer token olarak kullanılamaz.
_GROQ_KEY_IS_ORG_ID = bool(GROQ_KEY and GROQ_KEY.strip().startswith("org_"))
if _GROQ_KEY_IS_ORG_ID:
    GROQ_KEY = ""
    _SECRET_STATUS["GROQ_KEY"] = "org_ biçimindeki değer organizasyon kimliği; geçerli Groq API anahtarı değil"

_REQUIRED_MISSING = []  # FD_KEY ve GROQ_KEY opsiyoneldir; ana uygulama bunlar olmadan da açılır.

# ══════════════════════════════════════════════════════════════════
# CSS
# ══════════════════════════════════════════════════════════════════
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700&family=Inter:wght@300;400;500;600;700;800&display=swap');
*{box-sizing:border-box}
html,body,[class*="css"]{font-family:'Inter',sans-serif}

/* ── RENK SİSTEMİ ──────────────────────────────────────
  Arka plan L1:  #09101e   (en koyu — card içi)
  Arka plan L2:  #0d1829   (panel zemin)
  Arka plan L3:  #111f35   (hover, alt element)
  Bölücü:        #1c2e44
  Etiket soluk:  #2a3a4a → #4a6880
  Etiket orta:   #7a9ab8
  Ana metin:     #a8c4d8 → #d0dce8
  Ev (mavi):     #4c9eff
  Dep (kırmızı): #ff7070
  Beraberlik:    #f5a623
  İyi/Pozitif:   #3ecf7a
  Kötü/Negatif:  #f87171
  Vurgu:         #00e5a0
  Dönüş:         #fbbf24
──────────────────────────────────────────────────── */

/* ── HERO ── */
.hero{
  background:linear-gradient(160deg,#06090f 0%,#0d1829 100%);
  border:1px solid #1c2e44;border-radius:14px;padding:1.6rem 2rem;
  margin-bottom:1.2rem;text-align:center;position:relative;overflow:hidden
}
.hero h1{color:#d0dce8;margin:0;font-size:1.7rem;font-weight:800;letter-spacing:-.8px}
.hero h1 span{color:#00e5a0}
.hero p{color:#9ab2c8;margin:.4rem 0 0;font-size:.78rem}

/* ── VS WRAPPER ── */
.vs-wrapper{background:#0d1829;border:1px solid #1c2e44;border-radius:14px;overflow:hidden;margin-bottom:1rem}
.vs-header{
  display:grid;grid-template-columns:1fr auto 1fr;align-items:center;
  padding:1.1rem 1.5rem;background:#09101e;border-bottom:1px solid #1c2e44;gap:1rem
}
.vs-team{text-align:center}
.vs-team .t-name{font-size:1.05rem;font-weight:800;color:#d0dce8;letter-spacing:-.2px}
.vs-team .t-league{font-size:.78rem;color:#8fa9c1;margin-top:3px;text-transform:uppercase;letter-spacing:.08em}
.vs-team.home .t-name{color:#4c9eff}
.vs-team.away .t-name{color:#ff7070}
.vs-middle{text-align:center}
.vs-badge{background:#0d1829;border:1px solid #1c2e44;border-radius:9px;padding:7px 13px;display:inline-block}
.vs-badge .vb-vs{font-size:.78rem;color:#8fa9c1;font-weight:700;letter-spacing:.15em}
.vs-badge .vb-time{font-size:.9rem;font-weight:700;color:#00e5a0;font-family:'JetBrains Mono',monospace;display:block;margin-top:2px}
.vs-badge .vb-date{font-size:.78rem;color:#8fa9c1;margin-top:1px}

/* ── XG BAR ── */
.xg-bar-section{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.xg-bar-wrap{display:flex;align-items:center;height:26px;border-radius:5px;overflow:hidden;margin:5px 0}
.xg-bar-home{height:100%;display:flex;align-items:center;justify-content:flex-end;
  padding-right:9px;background:linear-gradient(90deg,#1a4ed8,#3b7afc);
  font-size:.75rem;font-weight:700;color:#c8dbff;font-family:'JetBrains Mono',monospace;transition:width .5s}
.xg-bar-mid{background:#060c17;padding:0 5px;display:flex;align-items:center;
  font-size:.78rem;color:#1c2e44;font-weight:700;white-space:nowrap;height:100%}
.xg-bar-away{height:100%;display:flex;align-items:center;
  padding-left:9px;background:linear-gradient(90deg,#c92b2b,#f05050);
  font-size:.75rem;font-weight:700;color:#ffd0d0;font-family:'JetBrains Mono',monospace;transition:width .5s}
.xg-label{display:flex;justify-content:space-between;font-size:.78rem;color:#9ab2c8;margin-top:3px}

/* ── VERİ PANELİ (2 sütun) ── */
.data-panel{display:grid;grid-template-columns:1fr 1fr;border-bottom:1px solid #1c2e44}
.dp-col{padding:.9rem 1.5rem}
.dp-col.home-col{border-right:1px solid #1c2e44}
.dp-section-title{font-size:.78rem;font-weight:700;letter-spacing:.13em;text-transform:uppercase;
  color:#9ab2c8;margin-bottom:6px;padding-bottom:3px;border-bottom:1px solid #1c2e44}
.dp-row{display:flex;justify-content:space-between;align-items:center;padding:3px 0;border-bottom:1px solid #0d1423}
.dp-row:last-child{border-bottom:none}
.dp-row .dr-label{font-size:.78rem;color:#9ab2c8}
.dp-row .dr-val{font-size:.74rem;font-weight:600;color:#a8c4d8;font-family:'JetBrains Mono',monospace}
.dp-row .dr-val.good{color:#3ecf7a}
.dp-row .dr-val.bad{color:#f87171}
.dp-row .dr-val.warn{color:#f5a623}

/* Form rozetleri */
.form-badges{display:flex;gap:4px;flex-wrap:wrap;margin:3px 0}
.fb{width:23px;height:23px;border-radius:4px;display:flex;align-items:center;justify-content:center;font-size:.78rem;font-weight:700}
.fb.g{background:#04200e;color:#3ecf7a;border:1px solid #1a5c32}
.fb.b{background:#1a1600;color:#f5a623;border:1px solid #6b4400}
.fb.m{background:#200606;color:#f87171;border:1px solid #6b1c1c}

/* Skor rozetleri */
.score-list{display:flex;gap:4px;flex-wrap:wrap;margin:3px 0}
.sc-badge{background:#111f35;border:1px solid #1c2e44;border-radius:4px;
  padding:2px 6px;font-size:.78rem;font-weight:600;color:#a8c4d8;font-family:'JetBrains Mono',monospace}
.sc-badge.iy{border-color:#1c2e44;color:#9ab2c8}

/* ── KARŞILAŞTIRMA SATIRI ── */
.vs-compare{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.vc-row{display:grid;grid-template-columns:1fr 90px 1fr;gap:6px;align-items:center;padding:4px 0;border-bottom:1px solid #0d1423}
.vc-row:last-child{border:none}
.vc-home{text-align:right}
.vc-away{text-align:left}
.vc-label{text-align:center;font-size:.78rem;color:#8fa9c1;font-weight:600;letter-spacing:.06em;text-transform:uppercase}
.vc-val{font-size:.8rem;font-weight:700;font-family:'JetBrains Mono',monospace}
.vc-val.better{color:#3ecf7a}
.vc-val.worse{color:#9ab2c8}
.vc-val.equal{color:#f5a623}

/* ── OLASILİK PANEL ── */
.prob-panel{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.ms-trio{display:grid;grid-template-columns:1fr 1fr 1fr;gap:7px;margin:7px 0}
.ms-box{background:#111f35;border:1px solid #1c2e44;border-radius:8px;padding:9px 6px;text-align:center}
.ms-box.fav-home{border-color:#1e4ed8;background:#081530}
.ms-box.fav-away{border-color:#b91c1c;background:#160808}
.ms-box.fav-draw{border-color:#b45309;background:#120e00}
.ms-box .mb-label{font-size:.78rem;color:#9ab2c8;text-transform:uppercase;letter-spacing:.1em;margin-bottom:3px}
.ms-box .mb-name{font-size:.78rem;color:#8fa9c1;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ms-box .mb-pct{font-size:1.35rem;font-weight:800;font-family:'JetBrains Mono',monospace}
.fav-home .mb-pct{color:#4c9eff}
.fav-away .mb-pct{color:#ff7070}
.fav-draw .mb-pct{color:#f5a623}
.default .mb-pct{color:#9ab2c8}

/* ── SKOR DAĞILIMI ── */
.skor-panel{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.skor-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:5px;margin:6px 0}
.skor-box{background:#111f35;border:1px solid #1c2e44;border-radius:6px;padding:7px 4px;text-align:center}
.skor-box .sb-score{font-size:.95rem;font-weight:700;color:#a8c4d8;font-family:'JetBrains Mono',monospace}
.skor-box .sb-pct{font-size:.78rem;color:#9ab2c8;margin-top:2px}
.skor-box.rank1{border-color:#b45309;background:#0e0a00}
.skor-box.rank1 .sb-score{color:#f5a623}
.skor-box.rank1 .sb-pct{color:#6b4400}
.skor-box.rank2{border-color:#1d4ed8;background:#06101e}
.skor-box.rank2 .sb-score{color:#4c9eff}
.skor-box.rank2 .sb-pct{color:#1e3a7a}
.skor-box.rank3{border-color:#166534;background:#041209}
.skor-box.rank3 .sb-score{color:#3ecf7a}

/* ── İY/MS KOMBOLAR ── */
.combo-panel{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.combo-title{font-size:.78rem;color:#9ab2c8;font-weight:700;letter-spacing:.12em;text-transform:uppercase;margin-bottom:8px}
.combo-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:5px}
.combo-cell{background:#111f35;border:1px solid #1c2e44;border-radius:6px;padding:7px 5px;text-align:center}
.combo-cell .cc-key{font-size:.88rem;font-weight:800;font-family:'JetBrains Mono',monospace;color:#9ab2c8}
.combo-cell .cc-pct{font-size:.78rem;color:#9ab2c8;margin-top:2px}
.combo-cell .cc-desc{font-size:.78rem;color:#8fa9c1;margin-top:1px}
.combo-cell.top1{border-color:#b45309;background:#0e0a00}
.combo-cell.top1 .cc-key{color:#f5a623}
.combo-cell.top1 .cc-pct{color:#7a5010}
.combo-cell.top2{border-color:#1d4ed8;background:#06101e}
.combo-cell.top2 .cc-key{color:#4c9eff}
.combo-cell.top2 .cc-pct{color:#1e3a7a}
.combo-cell.top3{border-color:#166534;background:#041209}
.combo-cell.top3 .cc-key{color:#3ecf7a}

/* ── DÖNÜŞ PANEL ── */
.donus-panel{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.donus-grid{display:grid;grid-template-columns:1fr 1fr;gap:9px}
.donus-card{background:#111f35;border:1px solid #1c2e44;border-radius:9px;padding:10px 12px}
.donus-card.hot21{border-color:#b45309;background:#0c0800}
.donus-card.hot12{border-color:#6d28d9;background:#070410}
.donus-card .dc-title{font-size:.78rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;margin-bottom:5px;color:#9ab2c8}
.donus-card.hot21 .dc-title{color:#f5a623}
.donus-card.hot12 .dc-title{color:#a78bfa}
.donus-card .dc-explain{font-size:.78rem;color:#9ab2c8;margin-bottom:6px;line-height:1.5}
.donus-row{display:flex;justify-content:space-between;align-items:center;padding:3px 0;border-bottom:1px solid #0d1423}
.donus-row:last-child{border:none}
.donus-row .dr-lbl{font-size:.78rem;color:#9ab2c8}
.donus-row .dr-v{font-size:.78rem;font-weight:700;font-family:'JetBrains Mono',monospace}

/* ── TAHMİN PANEL ── */
.tahmin-panel{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.pred-card{border-radius:8px;padding:10px 12px;margin:5px 0;display:flex;align-items:flex-start;gap:9px}
.pred-card.banko{background:#04180a;border:1px solid #166534}
.pred-card.orta{background:#060f20;border:1px solid #1d4ed8}
.pred-card.risky{background:#0e0800;border:1px solid #92400e}
.pred-card.skor{background:#070410;border:1px solid #5b21b6}
.pred-icon{font-size:.95rem;margin-top:2px}
.pred-body .pt{font-size:.78rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase}
.pred-card.banko .pt{color:#3ecf7a}
.pred-card.orta  .pt{color:#4c9eff}
.pred-card.risky .pt{color:#f5a623}
.pred-card.skor  .pt{color:#a78bfa}
.pred-body .pp{font-size:.82rem;font-weight:700;color:#d0dce8;margin:3px 0;font-family:'JetBrains Mono',monospace}
.pred-body .pw{font-size:.78rem;color:#9ab2c8;line-height:1.5}

/* ── ANALİZ METNİ ── */
.analiz-panel{padding:.9rem 1.5rem}
.analiz-title{font-size:.78rem;color:#9ab2c8;font-weight:700;letter-spacing:.12em;text-transform:uppercase;margin-bottom:6px}
.analiz-text{font-size:.76rem;color:#7a9ab8;line-height:1.85;white-space:pre-wrap;max-height:200px;overflow-y:auto}

/* ── GOL METRİKLER ── */
.gol-panel{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.gol-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:6px}
.gol-box{background:#111f35;border:1px solid #1c2e44;border-radius:7px;padding:8px 5px;text-align:center}
.gol-box .gb-label{font-size:.78rem;color:#9ab2c8;text-transform:uppercase;letter-spacing:.08em;margin-bottom:3px}
.gol-box .gb-val{font-size:1.1rem;font-weight:800;font-family:'JetBrains Mono',monospace}
.gol-box .gb-sub{font-size:.78rem;color:#9ab2c8;margin-top:2px}
.gol-box.high .gb-val{color:#3ecf7a}
.gol-box.mid  .gb-val{color:#f5a623}
.gol-box.low  .gb-val{color:#f87171}

/* ── H2H PANEL ── */
.h2h-panel{padding:.9rem 1.5rem;border-bottom:1px solid #1c2e44}
.h2h-score-list{display:flex;flex-wrap:wrap;gap:4px;margin:5px 0}
.h2h-sc{background:#111f35;border:1px solid #1c2e44;border-radius:4px;
  padding:2px 7px;font-size:.78rem;font-weight:600;color:#a8c4d8;font-family:'JetBrains Mono',monospace}
.h2h-sc.iy{border-color:#1c2e44;color:#9ab2c8}

/* ── DISCLAIMER ── */
.disclaimer{font-size:.78rem;color:#8fa9c1;text-align:center;padding:7px;border-top:1px solid #1c2e44}

/* ── PATTERN PANEL — YENİ TASARIM ── */
.pattern-wrap{background:#09101e;border:1px solid #1c2e44;border-radius:12px;margin:4px 0;overflow:hidden}
.pattern-header{background:#09101e;padding:.75rem 1.2rem;border-bottom:1px solid #1c2e44;
  display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.pattern-badge{background:#00e5a010;border:1px solid #00e5a028;
  color:#00e5a0;font-size:.78rem;font-weight:700;letter-spacing:.1em;
  text-transform:uppercase;padding:2px 8px;border-radius:20px}
.pattern-badge.b365{background:#0a1e4010;border-color:#1e4ed828;color:#4c9eff}
.pattern-title{font-size:.76rem;font-weight:700;color:#a8c4d8}
.pattern-n{font-size:.78rem;color:#9ab2c8;margin-left:auto;font-family:'JetBrains Mono',monospace}
.pattern-odds-row{background:#0d1829;padding:.5rem 1.2rem;border-bottom:1px solid #1c2e44;
  display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.pat-odd-box{text-align:center}
.pat-odd-lbl{font-size:.78rem;color:#9ab2c8;text-transform:uppercase;letter-spacing:.08em;display:block}
.pat-odd-val{font-size:.95rem;font-weight:700;font-family:'JetBrains Mono',monospace;display:block}
.pat-odd-box.home .pat-odd-val{color:#4c9eff}
.pat-odd-box.draw .pat-odd-val{color:#f5a623}
.pat-odd-box.away .pat-odd-val{color:#ff7070}
.pat-odd-sep{color:#1c2e44;font-size:1.2rem}
.pat-src{font-size:.78rem;color:#9ab2c8;margin-left:auto;
  background:#111f35;border:1px solid #1c2e44;border-radius:4px;padding:2px 8px}
.pat-src.bet365{color:#4c9eff;border-color:#1e4ed8;background:#06101e}
.pattern-body{padding:.9rem 1.2rem}
.pat-sec{margin-bottom:12px}
.pat-sec-lbl{font-size:.78rem;font-weight:700;letter-spacing:.13em;text-transform:uppercase;
  color:#9ab2c8;border-bottom:1px solid #1c2e44;padding-bottom:3px;margin-bottom:8px}
/* Sonuç üçlüsü */
.pat-res-trio{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px;margin-bottom:10px}
.pat-res-box{border-radius:6px;padding:7px 5px;text-align:center}
.pat-res-box .prb-lbl{font-size:.78rem;text-transform:uppercase;letter-spacing:.08em;margin-bottom:2px}
.pat-res-box .prb-big{font-size:1.25rem;font-weight:800;font-family:'JetBrains Mono',monospace}
.pat-res-box .prb-cnt{font-size:.78rem;margin-top:1px}
.pat-home{background:#081530;border:1px solid #1e4ed8}
.pat-home .prb-lbl,.pat-home .prb-cnt{color:#1e4ed8}
.pat-home .prb-big{color:#4c9eff}
.pat-draw{background:#120e00;border:1px solid #b45309}
.pat-draw .prb-lbl,.pat-draw .prb-cnt{color:#b45309}
.pat-draw .prb-big{color:#f5a623}
.pat-away{background:#160808;border:1px solid #b91c1c}
.pat-away .prb-lbl,.pat-away .prb-cnt{color:#b91c1c}
.pat-away .prb-big{color:#ff7070}
/* Skor listesi (bar formatı) */
.skor-bar-list{display:flex;flex-direction:column;gap:4px}
.skor-bar-row{display:flex;align-items:center;gap:7px}
.skor-bar-key{font-size:.8rem;font-weight:700;font-family:'JetBrains Mono',monospace;min-width:32px;color:#a8c4d8}
.skor-bar-track{flex:1;height:4px;background:#1c2e44;border-radius:3px;overflow:hidden}
.skor-bar-fill{height:100%;border-radius:3px}
.skor-bar-pct{font-size:.78rem;font-family:'JetBrains Mono',monospace;min-width:38px;text-align:right;color:#7a9ab8}
.skor-bar-cnt{font-size:.78rem;color:#9ab2c8;min-width:24px}
/* Dönüş kombolar */
.pat-combo-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:5px;margin-bottom:10px}
.pat-combo-cell{border-radius:6px;padding:6px 4px;text-align:center;background:#111f35;border:1px solid #1c2e44}
.pat-combo-cell.donus{background:#0e0900;border-color:#b45309}
.pat-combo-cell .pcc-key{font-size:.85rem;font-weight:800;font-family:'JetBrains Mono',monospace;color:#9ab2c8}
.pat-combo-cell.donus .pcc-key{color:#f5a623}
.pat-combo-cell .pcc-pct{font-size:.78rem;font-family:'JetBrains Mono',monospace;margin-top:2px;color:#9ab2c8}
.pat-combo-cell.donus .pcc-pct{color:#f5a623}
.pat-combo-cell .pcc-cnt{font-size:.78rem;color:#8fa9c1;margin-top:1px}
/* Notable dönüş satırları */
.notable-row{display:flex;align-items:center;gap:8px;padding:5px 8px;margin:3px 0;
  background:#0e0900;border-left:3px solid #b45309;border-radius:0 6px 6px 0}
.notable-combo{font-size:.82rem;font-weight:800;color:#f5a623;font-family:'JetBrains Mono',monospace;min-width:36px}
.notable-text{font-size:.78rem;color:#a8c4d8;flex:1}
.notable-pct{font-size:.8rem;font-weight:700;color:#f5a623;font-family:'JetBrains Mono',monospace}
.notable-cnt{font-size:.78rem;color:#9ab2c8;margin-left:4px}

/* ── CANLI MAÇ MODÜLÜ ───────────────────────────────── */
.live-header{
  background:linear-gradient(90deg,#0d1829,#120808);
  border:1px solid #b91c1c;border-radius:12px;
  padding:.9rem 1.4rem;margin-bottom:.8rem;
  display:flex;align-items:center;gap:12px
}
.live-dot{width:9px;height:9px;border-radius:50%;background:#f87171;
  box-shadow:0 0 8px #f87171;animation:pulse 1.2s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.3}}
.live-badge{font-size:.78rem;font-weight:800;letter-spacing:.12em;color:#f87171;
  text-transform:uppercase;background:#1a0808;border:1px solid #b91c1c;
  border-radius:4px;padding:2px 8px}
.live-title{font-size:.82rem;font-weight:700;color:#d0dce8;flex:1}
.live-minute{font-size:1.1rem;font-weight:800;color:#f5a623;
  font-family:'JetBrains Mono',monospace}

/* Canlı skor kutusu */
.live-score-wrap{
  background:#09101e;border:1px solid #1c2e44;border-radius:12px;
  overflow:hidden;margin-bottom:.7rem
}
.live-score-row{
  display:grid;grid-template-columns:1fr auto 1fr;
  align-items:center;padding:1rem 1.4rem;gap:8px
}
.ls-team{text-align:center}
.ls-team .lst-name{font-size:.9rem;font-weight:700}
.ls-team .lst-name.home{color:#4c9eff}
.ls-team .lst-name.away{color:#ff7070}
.ls-team .lst-events{font-size:.78rem;color:#9ab2c8;margin-top:3px;min-height:14px}
.ls-score{text-align:center;background:#111f35;border-radius:8px;padding:6px 16px}
.ls-score .lss-main{font-size:1.8rem;font-weight:800;color:#d0dce8;
  font-family:'JetBrains Mono',monospace;letter-spacing:4px}
.ls-score .lss-ht{font-size:.78rem;color:#9ab2c8;margin-top:2px}

/* İstatistik bar */
.stat-bar-row{display:grid;grid-template-columns:48px 1fr 1fr 1fr 48px;
  gap:4px;align-items:center;padding:3px 1.4rem;border-bottom:1px solid #0d1423}
.stat-bar-row:last-child{border:none}
.sbr-val{font-size:.72rem;font-weight:700;font-family:'JetBrains Mono',monospace}
.sbr-val.home{color:#4c9eff;text-align:right}
.sbr-val.away{color:#ff7070;text-align:left}
.sbr-label{font-size:.78rem;color:#9ab2c8;text-align:center;letter-spacing:.04em}
.sbr-bars{display:flex;gap:2px;align-items:center;height:6px}
.sbr-bar-h{height:100%;border-radius:2px 0 0 2px;background:#4c9eff;opacity:.7}
.sbr-bar-a{height:100%;border-radius:0 2px 2px 0;background:#ff7070;opacity:.7}

/* Gol tavsiye kutuları */
.goal-rec-grid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:7px;margin:.7rem 0}
.goal-rec-box{border-radius:8px;padding:10px 8px;text-align:center;cursor:default}
.grb-label{font-size:.78rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;margin-bottom:3px}
.grb-bet{font-size:.88rem;font-weight:800;font-family:'JetBrains Mono',monospace;margin:2px 0}
.grb-odd{font-size:.78rem;font-family:'JetBrains Mono',monospace;margin-bottom:2px}
.grb-why{font-size:.78rem;line-height:1.4}
.grb-conf{font-size:.78rem;font-weight:700;margin-top:4px;letter-spacing:.06em}
.goal-rec-box.strong{background:#04180a;border:1px solid #166534}
.goal-rec-box.strong .grb-label,.goal-rec-box.strong .grb-conf{color:#3ecf7a}
.goal-rec-box.strong .grb-bet{color:#d0dce8}
.goal-rec-box.strong .grb-why{color:#9ab2c8}
.goal-rec-box.medium{background:#0e0a00;border:1px solid #b45309}
.goal-rec-box.medium .grb-label,.goal-rec-box.medium .grb-conf{color:#f5a623}
.goal-rec-box.medium .grb-bet{color:#d0dce8}
.goal-rec-box.medium .grb-why{color:#9ab2c8}
.goal-rec-box.risky{background:#060f20;border:1px solid #1d4ed8}
.goal-rec-box.risky .grb-label,.goal-rec-box.risky .grb-conf{color:#4c9eff}
.goal-rec-box.risky .grb-bet{color:#d0dce8}
.goal-rec-box.risky .grb-why{color:#9ab2c8}
.goal-rec-box.wait{background:#111f35;border:1px solid #1c2e44}
.goal-rec-box.wait .grb-label{color:#9ab2c8}
.goal-rec-box.wait .grb-bet{color:#9ab2c8}
.goal-rec-box.wait .grb-why{color:#8fa9c1}

/* Momentum bar */
.momentum-wrap{padding:.7rem 1.4rem;border-top:1px solid #1c2e44}
.mom-bar-track{height:8px;border-radius:4px;background:#1c2e44;overflow:hidden;margin:4px 0;position:relative}
.mom-bar-fill{height:100%;border-radius:4px;transition:width .5s}
.mom-labels{display:flex;justify-content:space-between;font-size:.78rem;color:#9ab2c8;margin-top:2px}

/* Canlı maç refresh */
.live-refresh-row{display:flex;align-items:center;gap:8px;
  font-size:.78rem;color:#9ab2c8;padding:.5rem 1.4rem;
  border-top:1px solid #1c2e44}
.live-updated{color:#3ecf7a;font-weight:600}

/* Streamlit overrides */
.block-container{padding-top:3.2rem;padding-bottom:3rem;max-width:1180px}
div[data-testid="stExpander"]{border:1px solid #24364f;border-radius:10px;overflow:hidden}
.stTabs [data-baseweb="tab-list"]{gap:4px;overflow-x:auto}
.stTabs [data-baseweb="tab"]{padding:8px 14px}
.stTabs [data-baseweb="tab"] p{font-size:.95rem;font-weight:600}
div[data-testid="stMetric"]{background:#14203a;border:1px solid #24364f;border-radius:10px;padding:.6rem .9rem}
div[data-testid="stMetricValue"]{font-size:1.35rem}
.app-title{font-size:1.5rem;font-weight:800;color:#e6edf5;line-height:1.3}
.app-title span{color:#00c48c}
/* Özet kutuları: telefonda da yan yana */
.st-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(96px,1fr));gap:8px;margin:.2rem 0 .7rem}
.st-box{background:#14203a;border:1px solid #24364f;border-radius:10px;padding:.5rem .7rem}
.st-box div{color:#9ab2c8;font-size:.78rem;line-height:1.25}
.st-box b{color:#e6edf5;font-size:1.2rem;font-variant-numeric:tabular-nums}
/* Kupon kartı */
.cp-card{background:#111c31;border:1px solid #24364f;border-radius:12px;overflow:hidden;margin:.3rem 0 .8rem}
.cp-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 14px;padding:.7rem 1rem;border-bottom:1px solid #1d2c45}
.cp-row:last-child{border-bottom:none}
.cp-match{font-weight:700;color:#e6edf5;font-size:.95rem;overflow-wrap:anywhere}
.cp-meta{color:#9ab2c8;font-size:.8rem}
.cp-pick{color:#5ee0b5;font-weight:700;font-size:.92rem}
.cp-pct{text-align:right;font-weight:800;font-size:1.1rem;color:#e6edf5;font-variant-numeric:tabular-nums}
.cp-side{text-align:right;color:#9ab2c8;font-size:.8rem}
</style>
""", unsafe_allow_html=True)

_head_l, _head_r = st.columns([3, 2], vertical_alignment="center")
_head_l.markdown('<div class="app-title">⚽ Bet<span>Analyst</span> Pro</div>', unsafe_allow_html=True)
app_mode = _head_r.radio("Mod", ["📅 Maç Analizi", "🔴 Canlı Maçlar"], horizontal=True, label_visibility="collapsed")
if app_mode == "📅 Maç Analizi":
    _slot_date, _slot_league, _slot_btn = st.columns([1.1, 2.4, 1.2], vertical_alignment="bottom")
else:
    _slot_date = _slot_league = _slot_btn = st.sidebar.expander("Maç analizi seçimi", expanded=False)

# ══════════════════════════════════════════════════════════════════
# LİG KEŞFİ — madde 23-27, 35-36
# API-Football ANA kaynak, football-data.org YEDEK.
# ══════════════════════════════════════════════════════════════════

AF_BASE = "https://v3.football.api-sports.io"

# fd.org'un zaten desteklediği ~12 lig için AF lig id <-> fd.org kodu
# eşlemesi — SADECE fallback amaçlı. Ana kaynak artık AF.
_AF_ID_TO_FDORG = {
    39: "PL", 40: "ELC", 45: "FAC",
    140: "PD", 78: "BL1", 135: "SA",
    61: "FL1", 88: "DED", 94: "PPL",
    2: "CL", 3: "EL", 848: "ECL",
    71: "BSA",
}


# Kullanıcının özellikle istediği üst ligler. API-Football V3 lig ID'leri.
# Genel /leagues cevabında görünmeseler bile ID ile ayrıca sorgulanırlar.
_PRIORITY_LEAGUES = {}


# Ek veri sağlayıcıları. Highlightly'nin doğrudan hesabı ve RapidAPI aboneliği
# ayrı kimlik doğrulama yollarıdır; RAPIDAPI_KEY verilmediyse doğrudan Highlightly kullanılır.
HIGHLIGHTLY_BASE = "https://soccer.highlightly.net"
HIGHLIGHTLY_RAPID_BASE = "https://football-highlights-api.p.rapidapi.com"
API_NINJAS_BASE = "https://api.api-ninjas.com/v1"

# Bu liste yalnızca istek durumu ve hata türlerini tutar; API anahtarları asla yazılmaz.
_PROVIDER_DIAGNOSTICS = []

def _record_provider_diagnostic(provider, status, detail=""):
    try:
        msg = str(detail or "").replace("\n", " ").strip()[:220]
        _PROVIDER_DIAGNOSTICS.append({"provider": str(provider), "status": str(status), "detail": msg})
        if len(_PROVIDER_DIAGNOSTICS) > 30:
            del _PROVIDER_DIAGNOSTICS[:-30]
    except Exception:
        pass

_AF_SUSPENDED_KEY_HASH = None


def _af_key_fingerprint(af_key):
    """Store only a one-way fingerprint so a rotated key is not blocked."""
    if not af_key:
        return ""
    return hashlib.sha256(str(af_key).encode("utf-8")).hexdigest()[:20]


def _af_is_suspended(af_key):
    """Whether this exact API-Football key was reported as suspended in this session."""
    fingerprint = _af_key_fingerprint(af_key)
    if not fingerprint:
        return False
    try:
        if st.session_state.get("_af_suspended_key_fingerprint") == fingerprint:
            return True
    except Exception:
        pass
    return _AF_SUSPENDED_KEY_HASH == fingerprint


def _af_mark_suspended(af_key, detail=""):
    """Stop repeating requests with an API-Football account the provider suspended."""
    global _AF_SUSPENDED_KEY_HASH
    fingerprint = _af_key_fingerprint(af_key)
    if not fingerprint:
        return
    _AF_SUSPENDED_KEY_HASH = fingerprint
    try:
        st.session_state["_af_suspended_key_fingerprint"] = fingerprint
    except Exception:
        pass
    _record_provider_diagnostic(
        "API-Football", "hesap askıda — bu oturumda devre dışı bırakıldı",
        "API-Football hesabının sağlayıcı tarafından askıya alındığı bildirildi. Diğer kaynaklara geçiliyor."
    )


def _af_payload_is_suspended(payload):
    if not isinstance(payload, dict):
        return False
    errors = payload.get("errors") or {}
    error_text = str(errors).lower()
    return ("account is suspended" in error_text
            or ("suspended" in error_text and "access" in error_text))


def _provider_diagnostic_text():
    if not _PROVIDER_DIAGNOSTICS:
        return "Sağlayıcılar yanıt vermedi veya bu tarih için kayıt bulamadı."
    lines, seen = [], set()
    for x in _PROVIDER_DIAGNOSTICS:
        line = f"• {x['provider']}: {x['status']}" + (f" — {x['detail']}" if x.get("detail") else "")
        if line not in seen:
            seen.add(line)
            lines.append(line)
    return "\n".join(lines[-16:])

# API Ninjas dokümantasyonunda listelenen futbol yarışmaları.
# tier: 0 = ana lig/ana turnuva, 1 = ikinci seviye lig, 2 = diğer ligler,
# 3 = kupa/uluslararası turnuva, 4 = kadın futbolu.
_NINJAS_COMPETITIONS = {
    "epl": ("Premier League", "England", 0),
    "laliga": ("La Liga", "Spain", 0),
    "bundesliga": ("Bundesliga", "Germany", 0),
    "seriea": ("Serie A", "Italy", 0),
    "ligue1": ("Ligue 1", "France", 0),
    "superlig": ("Süper Lig", "Turkey", 0),
    "danishsuperliga": ("Danish Superliga", "Denmark", 0),
    "eliteserien": ("Eliteserien", "Norway", 0),
    "eredivisie": ("Eredivisie", "Netherlands", 0),
    "primeiraliga": ("Primeira Liga", "Portugal", 0),
    "belgianproleague": ("Belgian Pro League", "Belgium", 0),
    "greeksuperleague": ("Super League", "Greece", 0),
    "austrianbundesliga": ("Austrian Bundesliga", "Austria", 0),
    "allsvenskan": ("Allsvenskan", "Sweden", 0),
    "rpl": ("Russian Premier League", "Russia", 0),
    "brasileirao": ("Brasileirão", "Brazil", 0),
    "ligaprofesional": ("Liga Profesional", "Argentina", 0),
    "ligamx": ("Liga MX", "Mexico", 0),
    "mls": ("MLS", "United States", 0),
    "saudiproleague": ("Saudi Pro League", "Saudi Arabia", 0),
    "j1league": ("J1 League", "Japan", 0),
    "championship": ("Championship", "England", 1),
    "leagueone": ("League One", "England", 1),
    "leaguetwo": ("League Two", "England", 1),
    "laliga2": ("LaLiga 2", "Spain", 1),
    "bundesliga2": ("2. Bundesliga", "Germany", 1),
    "serieb": ("Serie B", "Italy", 1),
    "ligue2": ("Ligue 2", "France", 1),
    "scottishpremiership": ("Scottish Premiership", "Scotland", 0),
    "uslc": ("USL Championship", "United States", 1),
    "csl": ("Chinese Super League", "China", 0),
    "isl": ("Indian Super League", "India", 0),
    "aleague": ("A-League Men", "Australia", 0),
    "nsl": ("National Soccer League", "New Zealand", 0),
    "uslsuperleague": ("USL Super League", "United States", 1),
    "premiereligue": ("Ligue 1 (Côte d'Ivoire)", "Côte d'Ivoire", 0),
    "acl": ("AFC Champions League", "Asia", 3),
    "cafcl": ("CAF Champions League", "Africa", 3),
    "libertadores": ("Copa Libertadores", "South America", 3),
    "sudamericana": ("Copa Sudamericana", "South America", 3),
    "ucl": ("UEFA Champions League", "Europe", 3),
    "uel": ("UEFA Europa League", "Europe", 3),
    "uecl": ("UEFA Conference League", "Europe", 3),
    "facup": ("FA Cup", "England", 3),
    "eflcup": ("EFL Cup", "England", 3),
    "copadelrey": ("Copa del Rey", "Spain", 3),
    "dfbpokal": ("DFB-Pokal", "Germany", 3),
    "coppaitalia": ("Coppa Italia", "Italy", 3),
    "coupedefrance": ("Coupe de France", "France", 3),
    "usopencup": ("US Open Cup", "United States", 3),
    "leaguescup": ("Leagues Cup", "North America", 3),
    "concacafcc": ("CONCACAF Champions Cup", "North America", 3),
    "clubworldcup": ("FIFA Club World Cup", "World", 3),
    "worldcup": ("FIFA World Cup", "World", 3),
    "wcqeurope": ("World Cup Qualifiers Europe", "Europe", 3),
    "wcqsouthamerica": ("World Cup Qualifiers South America", "South America", 3),
    "wcqnorthamerica": ("World Cup Qualifiers North America", "North America", 3),
    "wcqasia": ("World Cup Qualifiers Asia", "Asia", 3),
    "wcqafrica": ("World Cup Qualifiers Africa", "Africa", 3),
    "nationsleague": ("UEFA Nations League", "Europe", 3),
    "euro": ("UEFA European Championship", "Europe", 3),
    "euroqualifying": ("UEFA Euro Qualifiers", "Europe", 3),
    "copaamerica": ("Copa América", "South America", 3),
    "afcon": ("Africa Cup of Nations", "Africa", 3),
    "asiancup": ("AFC Asian Cup", "Asia", 3),
    "goldcup": ("CONCACAF Gold Cup", "North America", 3),
    "concacafnationsleague": ("CONCACAF Nations League", "North America", 3),
    "friendlies": ("International Friendlies", "World", 3),
    "wsl": ("Women's Super League", "England", 4),
    "ligaf": ("Liga F", "Spain", 4),
    "aleaguewomen": ("A-League Women", "Australia", 4),
    "uwcl": ("UEFA Women's Champions League", "Europe", 4),
    "womensworldcup": ("FIFA Women's World Cup", "World", 4),
    "womenseuro": ("UEFA Women's Euro", "Europe", 4),
}


def _provider_headers(provider="highlightly"):
    if provider == "rapidapi":
        return {"x-rapidapi-key": RAPIDAPI_KEY,
                "x-rapidapi-host": "football-highlights-api.p.rapidapi.com"}
    return {"x-rapidapi-key": HIGHLIGHTLY_KEY}


def _hl_request(path, params=None, timeout=20):
    """Highlightly direct API → optional RapidAPI mirror; records safe diagnostics."""
    attempts = []
    if HIGHLIGHTLY_KEY:
        attempts.append(("Highlightly", HIGHLIGHTLY_BASE, _provider_headers("highlightly")))
    if RAPIDAPI_KEY:
        attempts.append(("Highlightly/RapidAPI", HIGHLIGHTLY_RAPID_BASE, _provider_headers("rapidapi")))
    first_empty_payload = {}
    if not attempts:
        _record_provider_diagnostic("Highlightly", "anahtar bulunamadı")
        return {}
    for provider_name, base, headers in attempts:
        try:
            response = requests.get(f"{base}/{path.lstrip('/')}",
                                    params=params or {}, headers=headers, timeout=timeout)
            if response.status_code == 200:
                try:
                    payload = response.json()
                except Exception:
                    _record_provider_diagnostic(provider_name, "HTTP 200", "JSON yanıtı okunamadı")
                    continue
                has_rows = False
                if isinstance(payload, list):
                    has_rows = bool(payload)
                elif isinstance(payload, dict):
                    has_rows = any(isinstance(payload.get(k), list) and payload.get(k)
                                   for k in ("data", "matches", "groups", "results", "response"))
                if has_rows:
                    _record_provider_diagnostic(provider_name, "başarılı", f"{path}: kayıt bulundu")
                    return payload
                if not first_empty_payload:
                    first_empty_payload = payload if isinstance(payload, dict) else {}
                plan = payload.get("plan", {}) if isinstance(payload, dict) else {}
                plan_msg = plan.get("message", "") if isinstance(plan, dict) else ""
                _record_provider_diagnostic(provider_name, "HTTP 200 / boş sonuç", plan_msg or path)
            else:
                body = (response.text or "").replace("\n", " ")[:160]
                _record_provider_diagnostic(provider_name, f"HTTP {response.status_code}", body)
        except requests.exceptions.Timeout:
            _record_provider_diagnostic(provider_name, "zaman aşımı")
        except requests.exceptions.RequestException as exc:
            _record_provider_diagnostic(provider_name, type(exc).__name__)
        except Exception as exc:
            _record_provider_diagnostic(provider_name, type(exc).__name__)
    return first_empty_payload


@st.cache_data(ttl=21600, show_spinner=False)
def highlightly_fetch_all_leagues(_key, _rapid_key=""):
    """Highlightly lig kataloğunu pagination ile çeker (API limitlerine saygılı)."""
    if not (_key or _rapid_key):
        return []
    rows, offset, page_size, total = [], 0, 100, None
    # _hl_request uses module-level keys; cache arguments are intentionally passed for invalidation.
    for _ in range(40):
        payload = _hl_request("leagues", {"limit": page_size, "offset": offset}, timeout=25)
        data = payload.get("data", []) if isinstance(payload, dict) else []
        if not data:
            break
        rows.extend(data)
        pagination = payload.get("pagination", {}) if isinstance(payload, dict) else {}
        total = pagination.get("totalCount", total)
        offset += len(data)
        if len(data) < page_size or (total is not None and offset >= total):
            break
    return rows


def _hl_list(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("data", "matches", "results", "response"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


def _hl_normalize_match(m):
    state = (m.get("state") or {})
    desc = str(state.get("description") or "Unknown").lower()
    status_map = {
        "not started": "SCHEDULED", "to be announced": "SCHEDULED",
        "first half": "IN_PLAY", "second half": "IN_PLAY", "extra time": "IN_PLAY",
        "in progress": "IN_PLAY", "half time": "PAUSED", "break time": "PAUSED",
        "penalties": "IN_PLAY", "finished": "FINISHED", "finished after penalties": "FINISHED",
        "finished after extra time": "FINISHED", "awarded": "FINISHED",
        "postponed": "POSTPONED", "suspended": "SUSPENDED", "cancelled": "CANCELLED",
        "abandoned": "CANCELLED", "interrupted": "SUSPENDED",
    }
    score_data = state.get("score") or {}
    current = score_data.get("current") or ""
    nums = re.findall(r"\d+", str(current))
    h_score = int(nums[0]) if len(nums) > 0 else None
    a_score = int(nums[1]) if len(nums) > 1 else None
    league_obj = m.get("league") or {}
    # Highlightly matches şemasında ülke alanı maçın kök seviyesindedir;
    # lig listesi yanıtlarında farklı biçim gelebileceği için ikisini de destekle.
    country_obj = m.get("country") or (league_obj.get("country") if isinstance(league_obj, dict) else None)
    hl_country = (country_obj.get("name", "") if isinstance(country_obj, dict)
                  else str(country_obj or ""))
    return {
        "id": m.get("id"), "utcDate": m.get("date", ""),
        "status": status_map.get(desc, "SCHEDULED"),
        "homeTeam": {"id": (m.get("homeTeam") or {}).get("id"),
                     "name": (m.get("homeTeam") or {}).get("name", "?")},
        "awayTeam": {"id": (m.get("awayTeam") or {}).get("id"),
                     "name": (m.get("awayTeam") or {}).get("name", "?")},
        "score": {"fullTime": {"home": h_score, "away": a_score},
                  "halfTime": {"home": None, "away": None}},
        "goals": [], "_source": "highlightly",
        "_minute": state.get("clock") if isinstance(state.get("clock"), int) else None,
        "_hl_league_id": league_obj.get("id") if isinstance(league_obj, dict) else None,
        "_hl_league_name": league_obj.get("name") if isinstance(league_obj, dict) else "",
        "_hl_country": hl_country,
        "_source": "highlightly",
    }


@st.cache_data(ttl=90, show_spinner=False)
def highlightly_fixtures(_key, date_str, league_id=None, _rapid_key="", league_name=None, country_name=None):
    """Belirli lig veya tüm ligler için günün maçlarını sayfalayarak çeker.
    Lig ID'si bulunamazsa Highlightly'nin desteklediği leagueName/countryName filtrelerine düşer.
    """
    all_rows = []
    page_size = 100
    offsets = range(0, 500, page_size) if not league_id else (0,)
    seen_page_signatures = set()
    for offset in offsets:
        params = {
            "date": date_str,
            "timezone": "Europe/Istanbul",
            "limit": page_size,
            "offset": offset,
        }
        if league_id:
            params["leagueId"] = int(league_id)
        elif league_name:
            params["leagueName"] = str(league_name)
            if country_name:
                params["countryName"] = str(country_name)
        payload = _hl_request("matches", params, timeout=25)
        page_rows = [x for x in _hl_list(payload) if isinstance(x, dict)]
        if not page_rows:
            break
        page_signature = tuple(
            str(x.get("id") or x.get("matchId") or (
                x.get("date"), (x.get("homeTeam") or {}).get("name"),
                (x.get("awayTeam") or {}).get("name")
            )) for x in page_rows
        )
        if page_signature in seen_page_signatures:
            break
        seen_page_signatures.add(page_signature)
        all_rows.extend(page_rows)
        if league_id or len(page_rows) < page_size:
            break

    # Provider sayfalaması desteklenmiyorsa yinelenen ilk sayfaları tekilleştir.
    unique = {}
    for raw in all_rows:
        match_id = raw.get("id") or raw.get("matchId")
        key = str(match_id) if match_id is not None else (
            str(raw.get("date")),
            str((raw.get("homeTeam") or {}).get("name")),
            str((raw.get("awayTeam") or {}).get("name")),
        )
        unique[key] = raw
    return [_hl_normalize_match(x) for x in unique.values()]


@st.cache_data(ttl=1800, show_spinner=False)
def highlightly_lastfive(_key, team_id, _rapid_key=""):
    payload = _hl_request("last-five-games", {"teamId": int(team_id)}, timeout=20)
    rows = [_hl_normalize_match(x) for x in _hl_list(payload)]
    rows.sort(key=lambda x: x.get("utcDate", ""), reverse=True)
    return rows[:5]


@st.cache_data(ttl=1800, show_spinner=False)
def highlightly_h2h(_key, team1, team2, _rapid_key=""):
    payload = _hl_request("head-2-head", {"teamIdOne": int(team1), "teamIdTwo": int(team2)}, timeout=20)
    rows = [_hl_normalize_match(x) for x in _hl_list(payload)]
    rows.sort(key=lambda x: x.get("utcDate", ""), reverse=True)
    return rows


@st.cache_data(ttl=3600, show_spinner=False)
def highlightly_standings(_key, league_id, season, _rapid_key=""):
    payload = _hl_request("standings", {"leagueId": int(league_id), "season": int(season)}, timeout=20)
    groups = payload.get("groups", []) if isinstance(payload, dict) else []
    rows = []
    for group in groups:
        for item in group.get("standings", []) or []:
            total = item.get("total", {}) or {}
            rows.append({
                "team": {"id": (item.get("team") or {}).get("id")},
                "position": item.get("position"), "won": total.get("wins"),
                "draw": total.get("draws"), "lost": total.get("loses"),
                "goalDifference": (total.get("scoredGoals", 0) or 0) - (total.get("receivedGoals", 0) or 0),
                "points": item.get("points"),
            })
    return rows


@st.cache_data(ttl=90, show_spinner=False)
def ninjas_fixtures(_key, league_code, date_str):
    if not _key or not league_code:
        return []
    try:
        r = requests.get(f"{API_NINJAS_BASE}/soccermatches",
                         headers={"X-Api-Key": _key},
                         params={"league": league_code, "date": date_str}, timeout=20)
        if r.status_code != 200:
            _record_provider_diagnostic("API Ninjas", f"HTTP {r.status_code}", (r.text or "")[:160])
            return []
        payload = r.json()
        if not isinstance(payload, list):
            _record_provider_diagnostic("API Ninjas", "beklenmeyen yanıt", str(payload)[:160])
            return []
        rows = [_ninjas_normalize_match(x, league_code) for x in payload if isinstance(x, dict)]
        _record_provider_diagnostic("API Ninjas", "başarılı" if rows else "HTTP 200 / boş sonuç", f"{league_code}: {len(rows)} maç")
        return rows
    except requests.exceptions.Timeout:
        _record_provider_diagnostic("API Ninjas", "zaman aşımı")
        return []
    except requests.exceptions.RequestException as exc:
        _record_provider_diagnostic("API Ninjas", type(exc).__name__)
        return []
    except Exception as exc:
        _record_provider_diagnostic("API Ninjas", type(exc).__name__)
        return []


def _ninjas_normalize_match(m, league_code=None):
    status = str(m.get("status", "scheduled")).lower()
    status_map = {"scheduled": "SCHEDULED", "in_progress": "IN_PLAY", "final": "FINISHED",
                  "postponed": "POSTPONED", "canceled": "CANCELLED", "suspended": "SUSPENDED"}
    ps = m.get("period_scores") or {}
    psh, psa = ps.get("home") or [], ps.get("away") or []
    league_value = m.get("league") or {}
    if isinstance(league_value, dict):
        league_name = league_value.get("name") or league_value.get("league_name") or ""
        league_country = league_value.get("country") or ""
        if isinstance(league_country, dict):
            league_country = league_country.get("name") or ""
    else:
        league_name = str(league_value or "")
        league_country = ""
    slug = str(league_code or (league_value if isinstance(league_value, str) else "")).strip().lower()
    if slug in _NINJAS_COMPETITIONS:
        fallback_name, fallback_country, _fallback_tier = _NINJAS_COMPETITIONS[slug]
        league_name = fallback_name
        league_country = fallback_country
    return {
        "id": m.get("game_id"), "utcDate": m.get("start_time") or m.get("date", ""),
        "status": status_map.get(status, "SCHEDULED"),
        "homeTeam": {"id": (m.get("home_team") or {}).get("team_id"),
                     "name": (m.get("home_team") or {}).get("name", "?")},
        "awayTeam": {"id": (m.get("away_team") or {}).get("team_id"),
                     "name": (m.get("away_team") or {}).get("name", "?")},
        "score": {"fullTime": {"home": m.get("home_score"), "away": m.get("away_score")},
                  "halfTime": {"home": psh[0] if psh else None, "away": psa[0] if psa else None}},
        "goals": [], "_source": "api_ninjas", "_ninjas_league": m.get("league"),
        "_league_name": league_name, "_league_country": league_country,
    }


@st.cache_data(ttl=1800, show_spinner=False)
def ninjas_team_matches(_key, team_id, n):
    if not _key or not team_id:
        return []
    try:
        import datetime as _dt
        r = requests.get(f"{API_NINJAS_BASE}/soccermatches",
                         headers={"X-Api-Key": _key},
                         params={"team": team_id, "season": _dt.date.today().year, "offset": 0}, timeout=20)
        raw = r.json() if r.status_code == 200 else []
        if len(raw) < n:
            r = requests.get(f"{API_NINJAS_BASE}/soccermatches", headers={"X-Api-Key": _key},
                             params={"team": team_id, "season": _dt.date.today().year - 1, "offset": 0}, timeout=20)
            raw = raw + (r.json() if r.status_code == 200 else [])
        rows = [_ninjas_normalize_match(x) for x in raw if isinstance(x, dict)]
        rows = [x for x in rows if x.get("status") == "FINISHED"]
        rows.sort(key=lambda x: x.get("utcDate", ""), reverse=True)
        return rows[:n]
    except Exception:
        return []


@st.cache_data(ttl=3600, show_spinner=False)
def ninjas_standings(_key, league_code, season=None):
    if not _key or not league_code:
        return []
    params = {"league": league_code}
    if season:
        params["season"] = int(season)
    try:
        r = requests.get(f"{API_NINJAS_BASE}/soccerstandings",
                         headers={"X-Api-Key": _key}, params=params, timeout=20)
        if r.status_code != 200:
            return []
        rows = []
        for item in r.json():
            rows.append({
                "team": {"id": (item.get("team") or {}).get("team_id")},
                "position": item.get("league_rank"), "won": item.get("wins"),
                "draw": item.get("draws"), "lost": item.get("losses"),
                "goalDifference": item.get("goal_difference"), "points": item.get("points"),
            })
        return rows
    except Exception:
        return []


@st.cache_data(ttl=1800, show_spinner=False)
def ninjas_h2h(_key, team1, team2, n):
    rows = ninjas_team_matches(_key, team1, 50)
    picked = [x for x in rows if str(x.get("homeTeam", {}).get("id")) == str(team2)
              or str(x.get("awayTeam", {}).get("id")) == str(team2)]
    return picked[:n]


def _league_search_key(value):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "", s)


# Kullanıcının İddaa/HT-FT analizinde istediği lig evreni.
# Bunun dışındaki alt lig, bölgesel lig, genç ve kadın organizasyonları
# katalogdan ve "tüm hedef ligler" taramasından özellikle çıkarılır.
# Sıralama: önce ana ligler, sonra 2. ve 3. seviye ligler.
_CURATED_LEAGUE_SPECS = [
    # ANA LİGLER VE ANA TURNUVALAR
    {"key":"tr_superlig", "country":"Turkey", "country_aliases":["turkey","turkiye"], "name":"Trendyol Süper Lig", "aliases":["superlig","trendyolsuperlig","turkishsuperlig"], "tier":0},
    {"key":"eng_premier", "country":"England", "country_aliases":["england"], "name":"Premier League", "aliases":["premierleague","epl"], "tier":0},
    {"key":"uefa_cl", "country":"Europe", "country_aliases":["europe","uefa","world","international"], "name":"UEFA Champions League", "aliases":["uefachampionsleague","championsleague"], "tier":0},
    {"key":"uefa_ecl", "country":"Europe", "country_aliases":["europe","uefa","world","international"], "name":"UEFA Conference League", "aliases":["uefaconferenceleague","uefaeuropaconferenceleague","europaconferenceleague","conferenceleague"], "tier":0},
    {"key":"fr_ligue1", "country":"France", "country_aliases":["france"], "name":"Ligue 1", "aliases":["ligue1","frenchligue1"], "tier":0},
    {"key":"es_laliga", "country":"Spain", "country_aliases":["spain","espana"], "name":"LaLiga", "aliases":["laliga","primera division","spanishprimera"], "tier":0},
    {"key":"it_seriea", "country":"Italy", "country_aliases":["italy","italia"], "name":"Serie A", "aliases":["seriea","italianseriea"], "tier":0},
    {"key":"de_bundesliga", "country":"Germany", "country_aliases":["germany","deutschland"], "name":"Bundesliga", "aliases":["bundesliga","1bundesliga","germanbundesliga"], "tier":0},
    {"key":"nl_eredivisie", "country":"Netherlands", "country_aliases":["netherlands","holland","the netherlands"], "name":"Eredivisie", "aliases":["eredivisie","dutcheredivisie"], "tier":0},
    {"key":"be_proleague", "country":"Belgium", "country_aliases":["belgium"], "name":"Belgian Pro League", "aliases":["belgianproleague","jupilerproleague","firstdivisiona","proleague"], "tier":0},
    {"key":"sco_premiership", "country":"Scotland", "country_aliases":["scotland"], "name":"Scottish Premiership", "aliases":["scottishpremiership","premiership"], "tier":0},
    {"key":"at_bundesliga", "country":"Austria", "country_aliases":["austria","osterreich"], "name":"Austrian Bundesliga", "aliases":["austrianbundesliga","bundesliga","admiralbundesliga"], "tier":0},
    {"key":"dk_superliga", "country":"Denmark", "country_aliases":["denmark","danmark"], "name":"Danish Superliga", "aliases":["danishsuperliga","superliga","superligaen","3fsuperliga"], "tier":0},
    {"key":"ch_superleague", "country":"Switzerland", "country_aliases":["switzerland","schweiz","suisse"], "name":"Swiss Super League", "aliases":["swisssuperleague","switzerlandsuperleague","superleague"], "tier":0},
    {"key":"no_eliteserien", "country":"Norway", "country_aliases":["norway","norge"], "name":"Eliteserien", "aliases":["eliteserien","norwegianeliteserien"], "tier":0},
    {"key":"pl_ekstraklasa", "country":"Poland", "country_aliases":["poland","polska"], "name":"Ekstraklasa", "aliases":["ekstraklasa","polish-ekstraklasa"], "tier":0},
    {"key":"gr_superleague", "country":"Greece", "country_aliases":["greece","hellas"], "name":"Greek Super League", "aliases":["greeksuperleague","superleague1","superleague"], "tier":0},
    {"key":"ru_premier", "country":"Russia", "country_aliases":["russia","russianfederation"], "name":"Russian Premier League", "aliases":["russianpremierleague","premierleague","rpl"], "tier":0},
    {"key":"au_aleague", "country":"Australia", "country_aliases":["australia"], "name":"A-League Men", "aliases":["aleaguemen","aleague","australianaleague"], "tier":0},
    {"key":"jp_j1", "country":"Japan", "country_aliases":["japan"], "name":"J1 League", "aliases":["j1league","jleague1","meijiyasudaj1league"], "tier":0},
    {"key":"kr_kleague1", "country":"South Korea", "country_aliases":["southkorea","korea","korearepublic","republicofkorea"], "name":"K League 1", "aliases":["kleague1","kleague1"], "tier":0},
    {"key":"cn_superleague", "country":"China", "country_aliases":["china","prchina","peoplesrepublicofchina"], "name":"Chinese Super League", "aliases":["chinesesuperleague","superleague"], "tier":0},
    # İKİNCİ VE ÜÇÜNCÜ SEVİYE LİGLER
    {"key":"tr_1lig", "country":"Turkey", "country_aliases":["turkey","turkiye"], "name":"TFF 1. Lig", "aliases":["tff1lig","1lig","turkish1lig","turkishfirstleague","tfffirstleague"], "tier":1},
    {"key":"eng_championship", "country":"England", "country_aliases":["england"], "name":"Championship", "aliases":["championship","eflchampionship"], "tier":1},
    {"key":"eng_leagueone", "country":"England", "country_aliases":["england"], "name":"League One", "aliases":["leagueone","eflleagueone"], "tier":1},
    {"key":"eng_leaguetwo", "country":"England", "country_aliases":["england"], "name":"League Two", "aliases":["leaguetwo","eflleaguetwo"], "tier":1},
    {"key":"es_laliga2", "country":"Spain", "country_aliases":["spain","espana"], "name":"LaLiga 2", "aliases":["laliga2","segunda division","segundadivision","laligahypermotion"], "tier":1},
    {"key":"it_serieb", "country":"Italy", "country_aliases":["italy","italia"], "name":"Serie B", "aliases":["serieb","italianserieb"], "tier":1},
    {"key":"fr_ligue2", "country":"France", "country_aliases":["france"], "name":"Ligue 2", "aliases":["ligue2","frenchligue2"], "tier":1},
    {"key":"de_bundesliga2", "country":"Germany", "country_aliases":["germany","deutschland"], "name":"2. Bundesliga", "aliases":["2bundesliga","bundesliga2","german2bundesliga"], "tier":1},
    {"key":"de_3liga", "country":"Germany", "country_aliases":["germany","deutschland"], "name":"3. Liga", "aliases":["3liga","3bundesliga","german3liga"], "tier":2},
    {"key":"nl_eerste", "country":"Netherlands", "country_aliases":["netherlands","holland","the netherlands"], "name":"Eerste Divisie", "aliases":["eerstedivisie","keuken kampioen divisie"], "tier":1},
    {"key":"uefa_el", "country":"Europe", "country_aliases":["europe","uefa","world","international"], "name":"UEFA Europa League", "aliases":["uefaeuropaleague","europaleague"], "tier":0},
    {"key":"pt_primeira", "country":"Portugal", "country_aliases":["portugal"], "name":"Primeira Liga", "aliases":['primeiraliga', 'ligaportugal'], "tier":0},
    {"key":"se_allsvenskan", "country":"Sweden", "country_aliases":["sweden"], "name":"Allsvenskan", "aliases":['allsvenskan'], "tier":0},
    {"key":"pt_liga2", "country":"Portugal", "country_aliases":["portugal"], "name":"Liga Portugal 2", "aliases":['ligaportugal2', 'segundaliga'], "tier":1},
    {"key":"se_superettan", "country":"Sweden", "country_aliases":["sweden"], "name":"Superettan", "aliases":['superettan'], "tier":1},
    {"key":"sco_champ", "country":"Scotland", "country_aliases":["scotland"], "name":"Scottish Championship", "aliases":['championship', 'scottishchampionship'], "tier":1},
    {"key":"eng_national", "country":"England", "country_aliases":["england"], "name":"National League", "aliases":['nationalleague'], "tier":2},
    {"key":"at_2liga", "country":"Austria", "country_aliases":["austria"], "name":"2. Liga", "aliases":['2liga'], "tier":1},
    {"key":"dk_1div", "country":"Denmark", "country_aliases":["denmark"], "name":"Danish 1. Division", "aliases":['1division', '1stdivision'], "tier":1},
    {"key":"no_1div", "country":"Norway", "country_aliases":["norway"], "name":"OBOS-ligaen", "aliases":['1division', 'obosligaen'], "tier":1},
    {"key":"pl_1liga", "country":"Poland", "country_aliases":["poland"], "name":"I Liga", "aliases":['iliga', '1liga'], "tier":1},
    {"key":"ch_challenge", "country":"Switzerland", "country_aliases":["switzerland"], "name":"Challenge League", "aliases":['challengeleague'], "tier":1},
    {"key":"jp_j2", "country":"Japan", "country_aliases":["japan"], "name":"J2 League", "aliases":['j2league'], "tier":1},
    {"key":"kr_k2", "country":"South Korea", "country_aliases":["southkorea"], "name":"K League 2", "aliases":['kleague2'], "tier":1},
    {"key":"tr_2lig", "country":"Turkey", "country_aliases":["turkey"], "name":"TFF 2. Lig", "aliases":['2lig', 'tff2lig'], "tier":2},
    {"key":"be_challenger", "country":"Belgium", "country_aliases":["belgium"], "name":"Challenger Pro League", "aliases":["challengerproleague","firstdivisionb","belgianfirstdivisionb"], "tier":1},
]


# API-Football lig ID'leri: eşleşme isimden değil ID'den yapılır.
_CURATED_AF_IDS = {
 "tr_superlig":203,"tr_1lig":204,"tr_2lig":205,"eng_premier":39,"eng_championship":40,"eng_leagueone":41,
 "eng_leaguetwo":42,"eng_national":43,"uefa_cl":2,"uefa_el":3,"uefa_ecl":848,"fr_ligue1":61,"fr_ligue2":62,"es_laliga":140,
 "es_laliga2":141,"it_seriea":135,"it_serieb":136,"de_bundesliga":78,"de_bundesliga2":79,"de_3liga":80,
 "nl_eredivisie":88,"nl_eerste":89,"be_proleague":144,"be_challenger":145,"sco_premiership":179,"sco_champ":180,
 "at_bundesliga":218,"at_2liga":219,"dk_superliga":119,"dk_1div":120,"ch_superleague":207,"ch_challenge":208,
 "no_eliteserien":103,"no_1div":104,"pl_ekstraklasa":106,"pl_1liga":107,"gr_superleague":197,"ru_premier":235,
 "au_aleague":188,"jp_j1":98,"jp_j2":99,"kr_kleague1":292,"kr_k2":293,"cn_superleague":169,
 "pt_primeira":94,"pt_liga2":95,"se_allsvenskan":113,"se_superettan":114,
}
_AF_ID_TO_CURATED = {v: k for k, v in _CURATED_AF_IDS.items()}
_TR_COUNTRY = {"Turkey":"Türkiye","England":"İngiltere","Europe":"Avrupa","France":"Fransa","Spain":"İspanya",
 "Italy":"İtalya","Germany":"Almanya","Netherlands":"Hollanda","Belgium":"Belçika","Scotland":"İskoçya",
 "Austria":"Avusturya","Denmark":"Danimarka","Switzerland":"İsviçre","Norway":"Norveç","Poland":"Polonya",
 "Greece":"Yunanistan","Russia":"Rusya","Australia":"Avustralya","Japan":"Japonya","South Korea":"Güney Kore",
 "China":"Çin","Portugal":"Portekiz","Sweden":"İsveç"}


_CURATED_NINJAS_CODES = {
    "uefa_el": "uel", "pt_primeira": "primeiraliga", "se_allsvenskan": "allsvenskan",
    "tr_superlig": "superlig", "eng_premier": "epl", "uefa_cl": "ucl", "uefa_ecl": "uecl",
    "fr_ligue1": "ligue1", "es_laliga": "laliga", "it_seriea": "seriea",
    "de_bundesliga": "bundesliga", "nl_eredivisie": "eredivisie",
    "be_proleague": "belgianproleague", "sco_premiership": "scottishpremiership",
    "at_bundesliga": "austrianbundesliga", "dk_superliga": "danishsuperliga",
    "no_eliteserien": "eliteserien", "gr_superleague": "greeksuperleague",
    "ru_premier": "rpl", "au_aleague": "aleague", "jp_j1": "j1league",
    "cn_superleague": "csl", "eng_championship": "championship",
    "eng_leagueone": "leagueone", "eng_leaguetwo": "leaguetwo",
    "es_laliga2": "laliga2", "it_serieb": "serieb", "fr_ligue2": "ligue2",
    "de_bundesliga2": "bundesliga2",
}

_CURATED_FD_CODES = {
    "eng_championship": "ELC", "pt_primeira": "PPL", "uefa_el": "EL",
    "eng_premier": "PL", "uefa_cl": "CL", "uefa_ecl": "ECL", "fr_ligue1": "FL1",
    "es_laliga": "PD", "it_seriea": "SA", "de_bundesliga": "BL1",
    "nl_eredivisie": "DED",
}


def _curated_spec_for_league(name, country=""):
    n = _league_search_key(name)
    c = _league_search_key(country)
    if not n:
        return None
    for spec in _CURATED_LEAGUE_SPECS:
        country_keys = {_league_search_key(x) for x in spec.get("country_aliases", [])}
        # A country-less fixture is accepted only for the unique UEFA competition names.
        if c and c not in country_keys:
            continue
        if not c and spec["key"] not in ("uefa_cl", "uefa_el", "uefa_ecl"):
            continue
        aliases = {_league_search_key(x) for x in spec["aliases"] + [spec["name"]]}
        # Exact normalized league-name matching is intentional: it prevents
        # "2. Bundesliga" being swallowed by "Bundesliga" and excludes youth,
        # qualification, regional or similarly named competitions.
        if n in aliases:
            return spec
    return None


def _build_curated_league_index(merged):
    """Return exactly the user's requested competitions, in the requested order."""
    curated = []
    for order, spec in enumerate(_CURATED_LEAGUE_SPECS):
        candidates = [x for x in merged
                      if _curated_spec_for_league(x.get("league_name", ""), x.get("country", ""))
                      and _curated_spec_for_league(x.get("league_name", ""), x.get("country", ""))["key"] == spec["key"]]
        # Prefer a provider-backed record; preserve all provider IDs from any aliases.
        candidates.sort(key=lambda x: (
            0 if x.get("af_id") else 1,
            0 if x.get("highlightly_id") else 1,
            0 if x.get("ninjas_code") else 1,
        ))
        if candidates:
            item = dict(candidates[0])
            for candidate in candidates[1:]:
                for field in ("af_id", "highlightly_id", "ninjas_code", "fd_code"):
                    if not item.get(field) and candidate.get(field):
                        item[field] = candidate[field]
                if not item.get("all_seasons") and candidate.get("all_seasons"):
                    item["all_seasons"] = candidate["all_seasons"]
        else:
            # Entry stays selectable; when a provider ID is unavailable, fixture search
            # resolves the league by exact league/country name across the active providers.
            item = {
                "league_id": -3000000 - order, "af_id": None,
                "highlightly_id": None, "ninjas_code": None, "fd_code": None,
                "provider": "auto", "logo": None, "country_code": "",
                "country_flag": None, "data_quality": 0.0,
                "current_season": date.today().year,
                "all_seasons": [date.today().year], "type": "Cup" if spec["key"] in ("uefa_cl", "uefa_el", "uefa_ecl") else "League",
            }
        item.update({
            "league_name": spec["name"], "country": spec["country"],
            "priority": spec["tier"], "curated_key": spec["key"],
            "curated_order": order, "curated_tier": spec["tier"],
            "af_id": _CURATED_AF_IDS.get(spec["key"]),
        })
        if not item.get("all_seasons"):
            item["all_seasons"] = [item.get("current_season") or date.today().year]
        curated.append(item)
    return curated


def _league_priority(name, country="", tier_hint=None):
    """Sıralama: öne çıkan ana ligler, ikinci ligler, diğer ligler, kupalar, kadın ligleri."""
    if tier_hint is not None:
        try:
            return int(tier_hint)
        except (TypeError, ValueError):
            pass

    curated_spec = _curated_spec_for_league(name, country)
    if curated_spec:
        return int(curated_spec["tier"])

    n = _league_search_key(name)
    c = _league_search_key(country)

    if any(x in n for x in ("women", "womens", "kadın", "kadin", "liga" + "f")):
        return 4

    # Büyük uluslararası kupalar da görünür kalsın; liglerin arkasında sıralanır.
    if any(x in n for x in (
        "championsleague", "europaleague", "conferenceleague", "worldcup",
        "facup", "eflcup", "copadelrey", "dfbpokal", "coppaitalia",
        "coupedefrance", "libertadores", "sudamericana", "nationsleague",
        "euroqualifying", "copaamerica", "africacup", "asiancup", "goldcup",
        "friendlies", "cup", "copa"
    )):
        return 3

    # Tanınmış ana ligler ilk sırada. Normalizasyon Türkçe karakterleri de sadeleştirir.
    main_names = (
        "premierleague", "laliga", "primeraDivision", "bundesliga", "seriea",
        "ligue1", "superlig", "trendyolsuperlig", "ekstraklasa", "danishsuperliga",
        "eliteserien", "eredivisie", "primeiraliga", "belgianproleague",
        "jupilerproleague", "scottishpremiership", "mls", "brasileirao",
        "ligaprofesional", "ligamx", "saudiproleague", "j1league", "allsvenskan",
        "russianpremierleague", "austrianbundesliga", "greeksuperleague",
        "turkishsuperlig", "superleaguegreece", "chinesesuperleague",
        "indianSuperLeague", "aleaguemen"
    )
    if any(_league_search_key(x) in n for x in main_names):
        return 0
    # Bazı sağlayıcılar üst lig adını yalnızca "Superliga" olarak döndürür.
    if c == "denmark" and n in ("superliga", "superligaen"):
        return 0
    if c == "poland" and "ekstraklasa" in n:
        return 0
    if c == "norway" and "eliteserien" in n:
        return 0
    if c == "turkey" and "superlig" in n:
        return 0

    # İkinci seviye ligleri ana liglerin hemen arkasına al.
    second_markers = (
        "championship", "leagueone", "leaguetwo", "laliga2", "bundesliga2",
        "serieb", "ligue2", "segunda", "2bundesliga", "firstdivision",
        "seconddivision", "division2", "1division", "1liga", "iliga", "2liga",
        "iiliga", "superettan", "challengerpro", "proleague2", "uslchampionship"
    )
    if any(x in n for x in second_markers):
        return 1

    return 2


def merge_league_providers(af_index, hl_rows):
    """AF + Highlightly + API Ninjas kataloglarını tek seçim listesinde birleştirir."""
    merged = []
    for row in af_index:
        x = dict(row)
        x.update({"provider": "af", "af_id": x.get("league_id"),
                  "highlightly_id": None, "ninjas_code": None, "priority": _league_priority(x.get("league_name"), x.get("country"))})
        merged.append(x)

    # Highlightly league response: data[] -> id/name/country/seasons[]
    for raw in hl_rows or []:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name") or ""
        country_obj = raw.get("country") or {}
        if isinstance(country_obj, dict):
            country = country_obj.get("name") or "Dünya / Uluslararası"
            country_code = country_obj.get("code", "")
        else:
            country = str(country_obj).strip() or "Dünya / Uluslararası"
            country_code = ""
        hid = raw.get("id")
        seasons = [s.get("season") for s in (raw.get("seasons") or [])
                   if isinstance(s, dict) and s.get("season")]
        if not hid or not name:
            continue
        key_name, key_country = _league_search_key(name), _league_search_key(country)
        match = next((x for x in merged if _league_search_key(x.get("league_name")) == key_name
                      and _league_search_key(x.get("country")) == key_country), None)
        if match:
            match["highlightly_id"] = hid
            if not match.get("all_seasons") and seasons:
                match["all_seasons"] = sorted(set(seasons), reverse=True)
            continue
        # Only Highlightly entry: synthetic negative ID is never sent to API-Football.
        synthetic = -abs(int(hid))
        if any(x.get("league_id") == synthetic for x in merged):
            synthetic = -(abs(int(hid)) + 100000000)
        merged.append({
            "league_id": synthetic, "af_id": None, "highlightly_id": hid, "ninjas_code": None,
            "league_name": name, "country": country, "country_code": country_code,
            "country_flag": None, "logo": raw.get("logo"), "type": "League",
            "current_season": max(seasons) if seasons else 2026,
            "all_seasons": sorted(set(seasons), reverse=True) if seasons else [2026],
            "data_quality": 0.0, "fd_code": None, "provider": "highlightly",
            "priority": _league_priority(name, country),
        })

    # API Ninjas publishes a fixed competition code list (no separate catalog endpoint).
    for slug, (name, country, tier) in _NINJAS_COMPETITIONS.items():
        key_name, key_country = _league_search_key(name), _league_search_key(country)
        aliases = {
            "superlig": {"superlig", "turkishsuperlig", "superleague"},
            "danishsuperliga": {"danishsuperliga", "superliga"},
            "eliteserien": {"eliteserien", "norwegianeliteserien"},
            "championship": {"championship", "eflchampionship"},
        }
        name_aliases = aliases.get(slug, {key_name})
        match = next((x for x in merged if _league_search_key(x.get("country")) == key_country
                      and (_league_search_key(x.get("league_name")) in name_aliases
                           or key_name in _league_search_key(x.get("league_name")))), None)
        if match is None:
            synthetic = -2000000 - len(merged)
            match = {
                "league_id": synthetic, "af_id": None, "highlightly_id": None, "ninjas_code": slug,
                "league_name": name, "country": country, "country_code": "", "country_flag": None,
                "logo": None, "type": "Cup" if tier == 3 else "League", "current_season": 2026,
                "all_seasons": [2026], "data_quality": 0.0, "fd_code": None,
                "provider": "api_ninjas", "priority": tier,
            }
            merged.append(match)
        else:
            match["ninjas_code"] = slug
            match["priority"] = max(match.get("priority", 0), tier)
    # Katalogda başka lig bırakma: yalnızca talep edilen ligler ve turnuva.
    return _build_curated_league_index(merged)

def af_fetch_all_leagues(af_key):
    """API-Football katalogu; askıya alınmış hesapta istekleri durdurur."""
    if not af_key:
        return []
    if _af_is_suspended(af_key):
        _record_provider_diagnostic("API-Football lig kataloğu", "hesap askıda — atlandı")
        return []
    headers = {"x-apisports-key": af_key}
    found = {}
    try:
        r = requests.get(f"{AF_BASE}/leagues", headers=headers, timeout=20)
        if r.status_code == 200:
            payload = r.json()
            if _af_payload_is_suspended(payload):
                _af_mark_suspended(af_key)
                return []
            if isinstance(payload, dict):
                for item in payload.get("response", []) or []:
                    league_id = (item.get("league") or {}).get("id")
                    if league_id:
                        found[league_id] = item
        else:
            _record_provider_diagnostic("API-Football lig kataloğu", f"HTTP {r.status_code}")
    except Exception as exc:
        _record_provider_diagnostic("API-Football lig kataloğu", type(exc).__name__)
    # Only query the priority IDs if the general catalogue succeeded and the account is active.
    if found and not _af_is_suspended(af_key):
        for league_id in _PRIORITY_LEAGUES:
            if league_id in found:
                continue
            try:
                r = requests.get(f"{AF_BASE}/leagues", headers=headers,
                                 params={"id": league_id}, timeout=15)
                if r.status_code == 200:
                    payload = r.json()
                    if _af_payload_is_suspended(payload):
                        _af_mark_suspended(af_key)
                        break
                    for item in payload.get("response", []) or []:
                        returned_id = (item.get("league") or {}).get("id")
                        if returned_id:
                            found[returned_id] = item
            except Exception:
                continue
    return list(found.values())


def _league_data_quality(season_obj):
    """
    Madde 26/33 — DATA QUALITY SCORE.
    Uydurma bir yüzde DEĞİL: API-Football'un o sezon için gerçekten
    işaretlediği coverage bayraklarının (fixtures/events, lineups,
    statistics, standings, players, top_scorers, predictions, odds...)
    oranı. Böylece "%80 model güveni" gibi sahte kesinlik üretilmiyor.
    """
    cov = (season_obj or {}).get("coverage", {}) or {}
    fx = cov.get("fixtures", {}) or {}
    flags = [
        fx.get("events", False),
        fx.get("lineups", False),
        fx.get("statistics_fixtures", False),
        fx.get("statistics_players", False),
        cov.get("standings", False),
        cov.get("players", False),
        cov.get("top_scorers", False),
        cov.get("top_assists", False),
        cov.get("predictions", False),
        cov.get("odds", False),
    ]
    if not flags:
        return 0.0
    return round(sum(1 for f in flags if f) / len(flags) * 100, 1)


def build_league_index(raw_leagues):
    """
    Madde 24 — her lig için league_id, league_name, country, country_code,
    season, type, logo, current_season alanlarını normalize eder.
    Madde 32 — 'type' alanı (League/Cup) ile kupalar ligden ayrı işaretlenir,
    böylece kupa maçları lig maçlarıyla aynı kalibrasyon havuzuna girmez.
    """
    index = []
    for item in raw_leagues:
        lg = item.get("league", {}) or {}
        co = item.get("country", {}) or {}
        seasons = item.get("seasons", []) or []
        if not lg.get("id") or not seasons:
            continue
        current = next((s for s in seasons if s.get("current")), seasons[-1])
        season_years = sorted({s.get("year") for s in seasons if s.get("year")}, reverse=True)
        index.append({
            "league_id":      lg.get("id"),
            "league_name":    lg.get("name", "?"),
            "country":        co.get("name") or "Dünya / Uluslararası",
            "country_code":   co.get("code") or "",
            "country_flag":   co.get("flag"),
            "logo":           lg.get("logo"),
            "type":           lg.get("type", "League"),  # "League" | "Cup"
            "current_season": current.get("year"),
            "all_seasons":    season_years or [current.get("year")],
            "data_quality":   _league_data_quality(current),
            "fd_code":        _AF_ID_TO_FDORG.get(lg.get("id")),  # varsa fd.org yedek kodu
            "provider":       "af",
            "af_id":          lg.get("id"),
            "highlightly_id": None,
            "ninjas_code":    None,
            "priority":       _league_priority(lg.get("name", ""), co.get("name", "")),
        })
    return index


_AF_STATUS_MAP = {
    "NS": "SCHEDULED", "TBD": "SCHEDULED", "PST": "POSTPONED",
    "1H": "IN_PLAY", "HT": "PAUSED", "2H": "IN_PLAY",
    "ET": "IN_PLAY", "BT": "PAUSED", "P": "IN_PLAY",
    "FT": "FINISHED", "AET": "FINISHED", "PEN": "FINISHED",
    "CANC": "CANCELLED", "ABD": "CANCELLED", "AWD": "FINISHED", "WO": "FINISHED",
}


def af_normalize_fixture(fx):
    """
    API-Football fixture nesnesini football-data.org şemasına çevirir.
    Bu normalize edici sayesinde parse_form(), parse_h2h(), calc_xg(),
    render_vs_ui() gibi TÜM mevcut kod değişmeden, kaynağın AF mi
    fd.org mu olduğunu bilmeden çalışmaya devam eder.
    """
    fixture = fx.get("fixture", {}) or {}
    teams   = fx.get("teams", {}) or {}
    goals   = fx.get("goals", {}) or {}
    score   = fx.get("score", {}) or {}
    ht      = score.get("halftime") or {}
    status  = (fixture.get("status", {}) or {}).get("short", "")
    league  = fx.get("league", {}) or {}
    return {
        "id": fixture.get("id"),
        "utcDate": fixture.get("date", ""),
        "status": _AF_STATUS_MAP.get(status, status or "SCHEDULED"),
        "homeTeam": {"id": (teams.get("home") or {}).get("id"),
                     "name": (teams.get("home") or {}).get("name", "?")},
        "awayTeam": {"id": (teams.get("away") or {}).get("id"),
                     "name": (teams.get("away") or {}).get("name", "?")},
        "score": {
            "fullTime": {"home": goals.get("home"), "away": goals.get("away")},
            "halfTime": {"home": ht.get("home"), "away": ht.get("away")},
        },
        "goals": [],  # AF'de gol dakikaları /fixtures/events ile ayrı çekilir (canlı modda opsiyonel)
        "_minute": (fixture.get("status") or {}).get("elapsed"),
        "_af_league_id": league.get("id"),
        "_af_league_name": league.get("name"),
        "_af_country": league.get("country"),
        "_af_season": league.get("season"),
        "_source": "af",
    }


def af_fixtures_by_date(af_key, date_str, league_id=None, season=None):
    """API-Football fixture sorgusu; yerel tarih ve güvenli hata teşhisi ile."""
    if not af_key:
        _record_provider_diagnostic("API-Football", "anahtar bulunamadı")
        return []
    if _af_is_suspended(af_key):
        _record_provider_diagnostic("API-Football", "hesap askıda — atlandı")
        return []
    params = {"date": date_str, "timezone": "Europe/Istanbul"}
    if league_id: params["league"] = int(league_id)
    if season: params["season"] = int(season)
    try:
        r = requests.get(f"{AF_BASE}/fixtures", headers={"x-apisports-key": af_key},
                         params=params, timeout=25)
        if r.status_code != 200:
            _record_provider_diagnostic("API-Football", f"HTTP {r.status_code}", (r.text or "")[:160])
            return []
        payload = r.json()
        if _af_payload_is_suspended(payload):
            _af_mark_suspended(af_key)
            return []
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if errors:
            _record_provider_diagnostic("API-Football", "API hatası", str(errors)[:200])
            return []
        rows = payload.get("response", []) if isinstance(payload, dict) else []
        _record_provider_diagnostic("API-Football", "başarılı" if rows else "HTTP 200 / boş sonuç",
                                    f"league={league_id or 'all'}, season={season or 'auto'}, maç={len(rows)}")
        return rows if isinstance(rows, list) else []
    except requests.exceptions.Timeout:
        _record_provider_diagnostic("API-Football", "zaman aşımı")
        return []
    except requests.exceptions.RequestException as exc:
        _record_provider_diagnostic("API-Football", type(exc).__name__)
        return []
    except Exception as exc:
        _record_provider_diagnostic("API-Football", type(exc).__name__)
        return []


def af_fixtures_by_range(af_key, league_id, date_from, date_to):
    """API-Football from/to sorgusu; sezon parametresi zorlanmaz."""
    if not af_key or not league_id or _af_is_suspended(af_key):
        return []
    try:
        r = requests.get(f"{AF_BASE}/fixtures", headers={"x-apisports-key": af_key},
                         params={"league": int(league_id), "from": date_from, "to": date_to,
                                 "timezone": "Europe/Istanbul"}, timeout=25)
        if r.status_code != 200:
            _record_provider_diagnostic("API-Football tarih aralığı", f"HTTP {r.status_code}", (r.text or "")[:160])
            return []
        payload = r.json()
        if _af_payload_is_suspended(payload):
            _af_mark_suspended(af_key)
            return []
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if errors:
            _record_provider_diagnostic("API-Football tarih aralığı", "API hatası", str(errors)[:200])
            return []
        rows = payload.get("response", []) if isinstance(payload, dict) else []
        _record_provider_diagnostic("API-Football tarih aralığı", "başarılı" if rows else "boş sonuç",
                                    f"league={league_id}, maç={len(rows)}")
        return rows if isinstance(rows, list) else []
    except requests.exceptions.Timeout:
        _record_provider_diagnostic("API-Football tarih aralığı", "zaman aşımı")
        return []
    except requests.exceptions.RequestException as exc:
        _record_provider_diagnostic("API-Football tarih aralığı", type(exc).__name__)
        return []
    except Exception as exc:
        _record_provider_diagnostic("API-Football tarih aralığı", type(exc).__name__)
        return []


def af_lookup_league(af_key, league_name, country_name, target_date):
    """Lig kataloğu eksikse API-Football /leagues?search=... ile ID'yi bul."""
    if not af_key or not league_name or _af_is_suspended(af_key):
        return None, None
    try:
        params = {"search": str(league_name)}
        if country_name:
            params["country"] = str(country_name)
        response = requests.get(f"{AF_BASE}/leagues", headers={"x-apisports-key": af_key},
                                params=params, timeout=20)
        if response.status_code != 200:
            _record_provider_diagnostic("API-Football lig arama", f"HTTP {response.status_code}", (response.text or "")[:150])
            return None, None
        payload = response.json()
        if _af_payload_is_suspended(payload):
            _af_mark_suspended(af_key)
            return None, None
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if errors:
            _record_provider_diagnostic("API-Football lig arama", "API hatası", str(errors)[:180])
            return None, None
        candidates = payload.get("response", []) if isinstance(payload, dict) else []
        wanted_name = _league_search_key(league_name)
        wanted_names = {wanted_name}
        curated_spec = _curated_spec_for_league(league_name, country_name or "")
        if curated_spec:
            wanted_names.update(_league_search_key(x) for x in curated_spec.get("aliases", []))
            wanted_names.add(_league_search_key(curated_spec.get("name", "")))
        wanted_country = _league_search_key(country_name)
        date_year = int(str(target_date)[:4])
        matched = []
        for row in candidates:
            league = row.get("league") or {}
            country = row.get("country") or {}
            actual_name = _league_search_key(league.get("name"))
            actual_country = _league_search_key(country.get("name"))
            if actual_name not in wanted_names:
                continue
            if wanted_country and actual_country != wanted_country:
                continue
            seasons = row.get("seasons") or []
            years = [x.get("year") for x in seasons if isinstance(x, dict) and x.get("year")]
            preferred = date_year if date_year in years else (date_year - 1 if date_year - 1 in years else None)
            current = next((x.get("year") for x in seasons if isinstance(x, dict) and x.get("current")), None)
            season = preferred or current or (max(years) if years else date_year)
            matched.append((league.get("id"), season))
        if matched:
            _record_provider_diagnostic("API-Football lig arama", "lig ID bulundu", f"{league_name} / {country_name}")
            return matched[0]
        _record_provider_diagnostic("API-Football lig arama", "eşleşme yok", f"{league_name} / {country_name}")
        return None, None
    except requests.exceptions.Timeout:
        _record_provider_diagnostic("API-Football lig arama", "zaman aşımı")
        return None, None
    except requests.exceptions.RequestException as exc:
        _record_provider_diagnostic("API-Football lig arama", type(exc).__name__)
        return None, None
    except Exception as exc:
        _record_provider_diagnostic("API-Football lig arama", type(exc).__name__)
        return None, None


@st.cache_data(ttl=1800, show_spinner=False)
def af_team_fixtures(af_key, team_id, n):
    if not af_key or _af_is_suspended(af_key):
        return []
    try:
        r = requests.get(f"{AF_BASE}/fixtures", headers={"x-apisports-key": af_key},
                          params={"team": team_id, "last": n, "status": "FT"}, timeout=25)
        if r.status_code == 429 or r.status_code == 499:
            st.warning(f"⚠️ API-Football limiti doldu — takım (id:{team_id}) form verisi çekilemedi. "
                       f"Bu takımın tahminleri VARSAYILAN değerlere düşecek.")
            return []
        if r.status_code != 200:
            return []
        return r.json().get("response", [])
    except Exception:
        return []


@st.cache_data(ttl=1800, show_spinner=False)
def af_h2h_fixtures(af_key, team1_id, team2_id, n):
    if not af_key or _af_is_suspended(af_key):
        return []
    try:
        r = requests.get(f"{AF_BASE}/fixtures/headtohead", headers={"x-apisports-key": af_key},
                          params={"h2h": f"{team1_id}-{team2_id}", "last": n, "status": "FT"},
                          timeout=25)
        if r.status_code == 429 or r.status_code == 499:
            st.warning("⚠️ API-Football limiti doldu — H2H verisi çekilemedi.")
            return []
        if r.status_code != 200:
            return []
        return r.json().get("response", [])
    except Exception:
        return []


@st.cache_data(ttl=3600, show_spinner=False)
def af_standings_norm(af_key, league_id, season):
    """fd.org'un api_standings() çıktısıyla AYNI şemada (list of rows)."""
    if not af_key or not league_id or _af_is_suspended(af_key):
        return []
    try:
        r = requests.get(f"{AF_BASE}/standings", headers={"x-apisports-key": af_key},
                          params={"league": league_id, "season": season}, timeout=25)
        if r.status_code != 200:
            return []
        resp = r.json().get("response", [])
        if not resp:
            return []
        table = resp[0]["league"]["standings"][0]
        out = []
        for row in table:
            allrow = row.get("all", {}) or {}
            out.append({
                "team": {"id": row.get("team", {}).get("id")},
                "position": row.get("rank"),
                "won": allrow.get("win"),
                "draw": allrow.get("draw"),
                "lost": allrow.get("lose"),
                "goalDifference": row.get("goalsDiff"),
                "points": row.get("points"),
            })
        return out
    except Exception:
        return []


@st.cache_data(ttl=3600, show_spinner=False)
def af_topscorers_norm(af_key, league_id, season):
    """fd.org'un api_scorers() çıktısıyla AYNI şemada (list of {player,team,goals})."""
    if not af_key or not league_id or _af_is_suspended(af_key):
        return []
    try:
        r = requests.get(f"{AF_BASE}/players/topscorers", headers={"x-apisports-key": af_key},
                          params={"league": league_id, "season": season}, timeout=25)
        if r.status_code != 200:
            return []
        out = []
        for item in r.json().get("response", []):
            pl = item.get("player", {}) or {}
            stat0 = (item.get("statistics") or [{}])[0]
            out.append({
                "player": {"name": pl.get("name", "?")},
                "team": {"id": (stat0.get("team") or {}).get("id")},
                "goals": (stat0.get("goals") or {}).get("total", 0) or 0,
            })
        return out
    except Exception:
        return []


_SOFA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
                  "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1",
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.sofascore.com/",
    "Origin": "https://www.sofascore.com",
}

_SOFA_STATUS_MAP = {
    "notstarted": "SCHEDULED", "inprogress": "IN_PLAY", "halftime": "PAUSED",
    "finished": "FINISHED", "postponed": "POSTPONED", "canceled": "CANCELLED",
    "cancelled": "CANCELLED", "interrupted": "PAUSED", "abandoned": "CANCELLED",
}


@st.cache_data(ttl=180, show_spinner=False)
def sofascore_scheduled_events(date_str):
    """
    ÜÇÜNCÜ VERİ KAYNAĞI — Sofascore. API key GEREKTİRMEZ, dünya çapında
    kapsama sağlar (Türkiye, Norveç, Danimarka, Finlandiya dahil HER
    ülkenin maçlarını tek çağrıda döndürür). API-Football'un ücretsiz
    plan kısıtına (büyük 8 lig dışı ülkelerde güncel sezona erişim yok)
    takılan durumlarda son çare olarak kullanılır.

    ÖNEMLİ: Tüm dünyada o gün için sıfır event dönmesi gerçekçi değil —
    bu neredeyse her zaman bir İSTEK HATASIDIR (403 bot koruması, rate
    limit, ağ hatası, beklenmeyen yanıt formatı), "o gün dünya genelinde
    maç yok" değil. Bu yüzden hatayı sessizce yutmak yerine gerçek HTTP
    durumunu/istisnayı görünür şekilde bildiriyoruz.
    """
    try:
        r = requests.get(
            f"https://api.sofascore.com/api/v1/sport/football/scheduled-events/{date_str}",
            headers=_SOFA_HEADERS, timeout=20
        )
        if r.status_code == 403:
            st.warning("⚠️ Sofascore isteği ENGELLENDİ (HTTP 403) — muhtemelen bot koruması "
                       "(Cloudflare) sunucunun IP'sini engelliyor. Bu, kodda düzeltilemeyen "
                       "bir ağ/IP kısıtı; Streamlit Cloud'un paylaşımlı IP'si sık sık bu "
                       "tür korumalara takılabiliyor.")
            return []
        if r.status_code == 429:
            st.warning("⚠️ Sofascore rate limit (HTTP 429) — çok sık istek atılmış, birazdan tekrar dene.")
            return []
        if r.status_code != 200:
            st.warning(f"⚠️ Sofascore beklenmeyen HTTP durumu: {r.status_code} "
                       f"(yanıt: {r.text[:150]!r})")
            return []
        try:
            data = r.json()
        except Exception:
            st.warning("⚠️ Sofascore JSON olarak parse edilemeyen bir yanıt döndürdü "
                       "(muhtemelen bot-koruma HTML sayfası döndü, gerçek veri değil).")
            return []
        events = data.get("events")
        if events is None:
            st.warning(f"⚠️ Sofascore yanıtında beklenen 'events' alanı yok. "
                       f"Yanıtın anahtarları: {list(data.keys())[:10]}")
            return []
        return events
    except requests.exceptions.Timeout:
        st.warning("⚠️ Sofascore isteği zaman aşımına uğradı (20sn).")
        return []
    except requests.exceptions.ConnectionError as e:
        st.warning(f"⚠️ Sofascore'a bağlanılamadı (ağ hatası): {e}")
        return []
    except Exception as e:
        st.warning(f"⚠️ Sofascore isteğinde beklenmeyen hata: {type(e).__name__}: {e}")
        return []


def _sofa_text_match(name1, name2):
    def norm(s):
        s = (s or "").lower().strip()
        for a, b in {"ü":"u","ö":"o","ç":"c","ş":"s","ğ":"g","ı":"i","İ":"i"}.items():
            s = s.replace(a, b)
        return s
    n1, n2 = norm(name1), norm(name2)
    if not n1 or not n2:
        return False
    return n1 == n2 or n1 in n2 or n2 in n1


def _sofa_tournament_names(tour):
    """
    Bir event'in turnuva adını iki olası alandan da dener:
    tournament.name (genelde lig adı) VE tournament.uniqueTournament.name
    (bazı sporlarda/liglerde asıl kalıcı isim burada olur — sponsor adı
    değişse bile aynı kalır, örn. 'Süper Lig' vs 'Trendyol Süper Lig').
    """
    names = []
    if tour.get("name"):
        names.append(tour["name"])
    ut = tour.get("uniqueTournament") or {}
    if ut.get("name"):
        names.append(ut["name"])
    return names


def sofascore_find_league_events(date_str, league_name, country_name):
    events = sofascore_scheduled_events(date_str)
    matched = []
    for ev in events:
        tour = ev.get("tournament", {}) or {}
        cat  = tour.get("category", {}) or {}
        names = _sofa_tournament_names(tour)
        name_hit = any(_sofa_text_match(n, league_name) for n in names)
        if name_hit:
            # İsim tutuyorsa ülke de biliniyorsa çapraz kontrol et (aynı isimli
            # farklı ülkelerin liglerini karıştırmamak için) — ülke bilgisi
            # yoksa veya tutmuyorsa yine de kabul et (isim eşleşmesi yeterli).
            if country_name and cat.get("name") and not _sofa_text_match(cat.get("name"), country_name):
                continue
            matched.append(ev)
    return matched


def sofascore_debug_tournament_names(date_str, limit=40):
    """
    Teşhis amaçlı: o tarihte Sofascore'un GERÇEKTEN döndürdüğü turnuva
    adlarının (ülke ile birlikte) bir listesini verir. 'Boş' hatası
    alındığında kör atış yapmak yerine kullanıcıya gerçek isimleri
    gösterebilmek için.
    """
    events = sofascore_scheduled_events(date_str)
    seen = set()
    out = []
    for ev in events:
        tour = ev.get("tournament", {}) or {}
        cat = tour.get("category", {}) or {}
        for n in _sofa_tournament_names(tour):
            key = (n, cat.get("name", ""))
            if key not in seen:
                seen.add(key)
                out.append(f"{n} ({cat.get('name','?')})")
        if len(out) >= limit:
            break
    return out


def sofascore_normalize_event(ev):
    """Sofascore event -> fd.org şeması. parse_form/parse_h2h/calc_xg vb.
    hiç değişmeden, kaynağın Sofascore olduğunu bilmeden çalışır."""
    import datetime as _dt
    status = (ev.get("status", {}) or {}).get("type", "")
    home = ev.get("homeTeam", {}) or {}
    away = ev.get("awayTeam", {}) or {}
    hs = ev.get("homeScore", {}) or {}
    asc = ev.get("awayScore", {}) or {}
    ts = ev.get("startTimestamp")
    utc_str = ""
    if ts:
        try:
            utc_str = _dt.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            utc_str = ""
    tour = ev.get("tournament", {}) or {}
    season = ev.get("season", {}) or {}
    return {
        "id": ev.get("id"),
        "utcDate": utc_str,
        "status": _SOFA_STATUS_MAP.get(status, "SCHEDULED"),
        "homeTeam": {"id": home.get("id"), "name": home.get("name", "?")},
        "awayTeam": {"id": away.get("id"), "name": away.get("name", "?")},
        "score": {
            "fullTime": {"home": hs.get("current"), "away": asc.get("current")},
            "halfTime": {"home": hs.get("period1"), "away": asc.get("period1")},
        },
        "goals": [],
        "_sofa_tournament_id": tour.get("id"),
        "_sofa_season_id": season.get("id"),
    }


@st.cache_data(ttl=1800, show_spinner=False)
def sofascore_team_last_events(team_id, n):
    """Sofascore takım maç geçmişi — sayfa sayfa çeker (id uzayı Sofascore'a özel)."""
    all_events = []
    try:
        for page in range(0, 3):
            r = requests.get(
                f"https://api.sofascore.com/api/v1/team/{team_id}/events/last/{page}",
                headers=_SOFA_HEADERS, timeout=20
            )
            if r.status_code != 200:
                break
            data = r.json().get("events", [])
            if not data:
                break
            all_events.extend(data)
            if len(all_events) >= n:
                break
    except Exception:
        pass
    finished = [e for e in all_events if (e.get("status", {}) or {}).get("type") == "finished"]
    finished.sort(key=lambda e: e.get("startTimestamp", 0), reverse=True)
    return finished[:n]


@st.cache_data(ttl=3600, show_spinner=False)
def sofascore_standings(tournament_id, season_id):
    """fd.org api_standings() ile AYNI şema."""
    if not tournament_id or not season_id:
        return []
    try:
        r = requests.get(
            f"https://api.sofascore.com/api/v1/tournament/{tournament_id}/season/{season_id}/standings/total",
            headers=_SOFA_HEADERS, timeout=20
        )
        if r.status_code != 200:
            return []
        rows = (r.json().get("standings") or [{}])[0].get("rows", [])
        out = []
        for row in rows:
            team = row.get("team", {}) or {}
            out.append({
                "team": {"id": team.get("id")},
                "position": row.get("position"),
                "won": row.get("wins"),
                "draw": row.get("draws"),
                "lost": row.get("losses"),
                "goalDifference": (row.get("scoresFor", 0) or 0) - (row.get("scoresAgainst", 0) or 0),
                "points": row.get("points"),
            })
        return out
    except Exception:
        return []


@st.cache_data(ttl=3600, show_spinner=False)
def sofascore_topscorers(tournament_id, season_id):
    """fd.org api_scorers() ile AYNI şema — best-effort (Sofascore'un iç
    yapısı değişirse boş döner, uydurma veri üretmez)."""
    if not tournament_id or not season_id:
        return []
    try:
        r = requests.get(
            f"https://api.sofascore.com/api/v1/tournament/{tournament_id}/season/{season_id}/top-players/overall",
            headers=_SOFA_HEADERS, timeout=20
        )
        if r.status_code != 200:
            return []
        goals_list = (r.json().get("topPlayers") or {}).get("goals", [])
        out = []
        for item in goals_list:
            pl = item.get("player", {}) or {}
            team = pl.get("team", {}) or {}
            out.append({
                "player": {"name": pl.get("name", "?")},
                "team": {"id": team.get("id")},
                "goals": (item.get("statistics") or {}).get("goals", 0) or 0,
            })
        return out
    except Exception:
        return []


def sofascore_h2h_matches(event_id, n):
    """
    Best-effort H2H. Sofascore'un h2h/events endpoint'i her zaman net bir
    maç listesi vermeyebilir — parse edilemezse boş döner (parse_h2h({})
    zaten güvenli şekilde 'H2H verisi yok' olarak ele alınır, uydurma
    veri üretilmez).
    """
    try:
        r = requests.get(
            f"https://api.sofascore.com/api/v1/event/{event_id}/h2h/events",
            headers=_SOFA_HEADERS, timeout=20
        )
        if r.status_code != 200:
            return []
        events = r.json().get("events", []) or []
        finished = [e for e in events if (e.get("status", {}) or {}).get("type") == "finished"]
        finished.sort(key=lambda e: e.get("startTimestamp", 0), reverse=True)
        return finished[:n]
    except Exception:
        return []


def _fixture_league_meta(match):
    name = (match.get("_curated_league_name") or match.get("_hl_league_name")
            or match.get("_af_league_name") or match.get("_league_name") or "")
    country = (match.get("_curated_country") or match.get("_hl_country")
               or match.get("_af_country") or match.get("_league_country") or "")
    return name, country


def _mark_curated_fixture(match):
    name, country = _fixture_league_meta(match)
    if match.get("_curated_key"):
        return match
    if match.get("_af_league_id"):
        key = _AF_ID_TO_CURATED.get(match["_af_league_id"])
        spec = next((x for x in _CURATED_LEAGUE_SPECS if x["key"] == key), None)
    else:
        spec = _curated_spec_for_league(name, country)
    if not spec:
        return None
    match["_curated_key"] = spec["key"]
    match["_curated_order"] = _CURATED_LEAGUE_SPECS.index(spec)
    match["_curated_league_name"] = spec["name"]
    match["_curated_country"] = spec["country"]
    match["_curated_tier"] = spec["tier"]
    return match


# ══════════════════════════════════════════════════════════════════
# ANAHTARSIZ KAYNAKLAR — ESPN (fikstür, canlı, geçmiş) ve OpenLigaDB (3. Liga)
# ══════════════════════════════════════════════════════════════════
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
# TFF 1. Lig, 3. Liga, Belçika 2, İsviçre, Polonya ve Güney Kore ESPN'de yoktur.
_ESPN_CODES = {
    "tr_superlig": "tur.1", "eng_premier": "eng.1", "eng_championship": "eng.2", "eng_leagueone": "eng.3",
    "eng_leaguetwo": "eng.4", "eng_national": "eng.5", "uefa_cl": "uefa.champions", "uefa_el": "uefa.europa",
    "uefa_ecl": "uefa.europa.conf", "fr_ligue1": "fra.1", "fr_ligue2": "fra.2", "es_laliga": "esp.1",
    "es_laliga2": "esp.2", "it_seriea": "ita.1", "it_serieb": "ita.2", "de_bundesliga": "ger.1",
    "de_bundesliga2": "ger.2", "nl_eredivisie": "ned.1", "nl_eerste": "ned.2", "be_proleague": "bel.1",
    "sco_premiership": "sco.1", "sco_champ": "sco.2", "at_bundesliga": "aut.1", "dk_superliga": "den.1",
    "no_eliteserien": "nor.1", "gr_superleague": "gre.1", "ru_premier": "rus.1", "au_aleague": "aus.1",
    "jp_j1": "jpn.1", "cn_superleague": "chn.1", "pt_primeira": "por.1", "se_allsvenskan": "swe.1",
}


def _match_datetime(value):
    """Kaynak saatini Türkiye saatine çevirir (kaynaklar UTC veya +03:00 döndürebilir)."""
    import datetime as _dt
    try:
        d = _dt.datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    return d.astimezone(_dt.timezone(_dt.timedelta(hours=3)))


def _espn_halftime(comp, sides, final):
    """İY skoru: devre skorları varsa onlardan, yoksa gol dakikalarından.
    Golleri toplamı maç skoruyla tutmuyorsa None döner (yanlış İY üretmez)."""
    lines = [sides[x].get("linescores") or [] for x in ("home", "away")]
    try:
        if all(len(x) >= 2 for x in lines):
            return int(float(lines[0][0]["value"])), int(float(lines[1][0]["value"]))
    except (KeyError, TypeError, ValueError):
        pass
    if final == (0, 0):
        return 0, 0
    ids = [str((sides[x].get("team") or {}).get("id")) for x in ("home", "away")]
    total, first = [0, 0], [0, 0]
    for ev in comp.get("details") or []:
        if not ev.get("scoringPlay") or ev.get("shootout"):
            continue
        team = str((ev.get("team") or {}).get("id"))
        minute = re.match(r"\d+", str((ev.get("clock") or {}).get("displayValue") or ""))
        if team not in ids or not minute:
            return None, None
        i = ids.index(team)
        total[i] += 1
        if int(minute.group()) <= 45:
            first[i] += 1
    return tuple(first) if tuple(total) == final else (None, None)


def _espn_normalize(ev, key=None):
    try:
        comp = ev["competitions"][0]
        sides = {c["homeAway"]: c for c in comp["competitors"]}
        home, away = sides["home"], sides["away"]
        status = ev.get("status") or comp.get("status") or {}
        typ = status.get("type") or {}
    except (KeyError, IndexError, TypeError):
        return None
    name, state = str(typ.get("name", "")), typ.get("state")
    if any(x in name for x in ("POSTPONED", "CANCELED", "ABANDONED", "SUSPENDED")):
        st_name = "POSTPONED" if "POSTPONED" in name else "CANCELLED"
    elif state == "pre":
        st_name = "SCHEDULED"
    elif state == "in":
        st_name = "PAUSED" if "HALFTIME" in name else "IN_PLAY"
    else:
        st_name = "FINISHED" if typ.get("completed") else "CANCELLED"

    def goals(c):
        v = c.get("score")
        v = v.get("value") if isinstance(v, dict) else v
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None
    fh, fa = (goals(home), goals(away)) if st_name in ("FINISHED", "IN_PLAY", "PAUSED") else (None, None)
    if st_name == "FINISHED" and None in (fh, fa):
        return None
    period = status.get("period") or 0
    hh = ha = None
    if fh is not None and fa is not None:
        if st_name == "FINISHED" or period >= 2:
            hh, ha = _espn_halftime(comp, sides, (fh, fa))
        else:
            hh, ha = fh, fa
    clock = re.match(r"\d+", str(status.get("displayClock") or ""))
    spec = next((x for x in _CURATED_LEAGUE_SPECS if x["key"] == key), {})
    team = lambda c: {"id": str((c.get("team") or {}).get("id")), "name": (c.get("team") or {}).get("displayName", "?")}
    return {
        "id": f"espn-{ev.get('id')}", "utcDate": ev.get("date", ""), "status": st_name,
        "homeTeam": team(home), "awayTeam": team(away),
        "score": {"fullTime": {"home": fh, "away": fa}, "halfTime": {"home": hh, "away": ha}},
        "_odds": parse_espn_odds(comp.get("odds")), "_live": espn_live_stats(comp, sides) if state == "in" else None, "_fetched": time.time(),
        "_goals": [(str((x.get("team") or {}).get("id")), str(x["athletesInvolved"][0].get("id"))) for x in comp.get("details") or []
                   if x.get("scoringPlay") and not x.get("ownGoal") and not x.get("shootout") and x.get("athletesInvolved")],
        "_reds": [(str((x.get("team") or {}).get("id")), str(x["athletesInvolved"][0].get("id"))) for x in comp.get("details") or []
                  if x.get("redCard") and x.get("athletesInvolved")],
        "goals": [], "_source": "espn", "_minute": int(clock.group()) if clock and state == "in" else None,
        "_league_name": spec.get("name", ""), "_league_country": spec.get("country", ""),
    }


def _espn_get(path, params=None, key=None):
    for attempt in (1, 2):  # geçici ağ/sunucu hatasında bir kez daha dene
        try:
            r = requests.get(f"{ESPN_BASE}/{path}", params=params or {}, timeout=20)
            if r.status_code < 500 or attempt == 2:
                break
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
    r.raise_for_status()
    return [m for m in (_espn_normalize(e, key) for e in r.json().get("events") or []) if m]


@st.cache_data(ttl=45, show_spinner=False)
def _espn_scoreboard(key, first, last):
    return _espn_get(f"{_ESPN_CODES[key]}/scoreboard", {"dates": f"{first}-{last}", "limit": 400}, key)


def espn_day(dt, keys):
    """Verilen liglerin o günkü (Türkiye saati) maçları; ligler paralel sorgulanır."""
    import datetime as _dt
    from concurrent.futures import ThreadPoolExecutor
    day = _dt.date.fromisoformat(str(dt)[:10])
    first, last = ((day + _dt.timedelta(days=x)).strftime("%Y%m%d") for x in (-1, 1))

    def one(key):
        try:
            return _espn_scoreboard(key, first, last), None
        except Exception as exc:
            code = getattr(getattr(exc, "response", None), "status_code", None)
            return [], f"{key}: " + (f"HTTP {code}" if code else type(exc).__name__)
    keys = [k for k in keys if k in _ESPN_CODES]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(one, keys))
    rows = []
    for found, _err in results:
        for m in found:
            when = _match_datetime(m["utcDate"])
            if when and when.date() == day:
                rows.append(m)
    errors = [e for _r, e in results if e]
    if keys:
        _record_provider_diagnostic("ESPN", f"{len(rows)} maç" if not errors else f"{len(errors)} lig alınamadı",
                                    ", ".join(errors[:6]))
    return rows


@st.cache_data(ttl=3600, show_spinner=False)
def espn_team_matches(team_id):
    """Takımın tüm turnuvalardaki bitmiş maçları (Avrupa kupaları ve yeni yükselen takımlar için)."""
    rows = [m for m in _espn_get(f"all/teams/{team_id}/schedule") if m["status"] == "FINISHED"]
    if len(rows) < 5:  # sezon başı / kısa takvim: önceki sezonu da ekle
        try:
            seen = {m["id"] for m in rows}
            rows += [m for m in _espn_get(f"all/teams/{team_id}/schedule", {"season": date.today().year - 1})
                     if m["status"] == "FINISHED" and m["id"] not in seen]
        except requests.RequestException:
            pass
    return sorted(rows, key=lambda m: m["utcDate"], reverse=True)


@st.cache_data(ttl=300, show_spinner=False)
def _openliga_season(season):
    """Almanya 3. Liga: fikstür + gerçek İY skorları."""
    r = requests.get(f"https://api.openligadb.de/getmatchdata/bl3/{season}", timeout=25)
    r.raise_for_status()
    out = []
    for x in r.json() or []:
        res = {y.get("resultTypeID"): y for y in x.get("matchResults") or []}
        done = bool(x.get("matchIsFinished"))
        ft, ht = (res.get(2) or {}) if done else {}, (res.get(1) or {}) if done else {}
        if done and ft.get("pointsTeam1") is None:
            continue
        when = str(x.get("matchDateTimeUTC") or "")
        team = lambda t: {"id": str((t or {}).get("teamId")), "name": (t or {}).get("teamName", "?")}
        out.append({
            "id": f"ol-{x.get('matchID')}", "utcDate": when, "status": "FINISHED" if done else "SCHEDULED",
            "homeTeam": team(x.get("team1")), "awayTeam": team(x.get("team2")),
            "score": {"fullTime": {"home": ft.get("pointsTeam1"), "away": ft.get("pointsTeam2")},
                      "halfTime": {"home": ht.get("pointsTeam1"), "away": ht.get("pointsTeam2")}},
            "goals": [], "_source": "openliga", "_league_name": "3. Liga", "_league_country": "Germany"})
    return out


def openliga_day(dt):
    day = date.fromisoformat(str(dt)[:10])
    try:
        rows = _openliga_season(day.year if day.month >= 7 else day.year - 1)
    except Exception as exc:
        _record_provider_diagnostic("OpenLigaDB", type(exc).__name__, "3. Liga")
        return []
    out = []
    for m in rows:
        when = _match_datetime(m["utcDate"])
        if when and when.date() == day:
            out.append(m)
    return out


def _same_fixture(a, b):
    """İki kaynaktaki kayıt aynı maç mı? (takım adları kaynaklar arasında farklı yazılabilir)"""
    ta, tb = _match_datetime(a.get("utcDate")), _match_datetime(b.get("utcDate"))
    if ta and tb and abs((ta - tb).total_seconds()) > 20 * 3600:
        return False
    return all(match_team_name(a[x]["name"], [b[x]["name"]]) for x in ("homeTeam", "awayTeam"))


def _merge_curated_fixture_rows(af_rows, hl_rows):
    """Kaynakları birleştirir; aynı maç bir kez kalır, önce gelen kaynağın ID'leri korunur."""
    kept = {}
    for raw in list(af_rows or []) + list(hl_rows or []):
        if not isinstance(raw, dict):
            continue
        row = dict(raw)
        if not _mark_curated_fixture(row):
            continue
        group = kept.setdefault(row["_curated_key"], [])
        twin = next((x for x in group if _same_fixture(x, row)), None)
        if twin is None:
            group.append(row)
            twin = row
        if row.get("_source") == "espn":
            twin["_espn_ids"] = (row["homeTeam"]["id"], row["awayTeam"]["id"])
            twin["_espn_event"] = row["id"]
            twin["_espn_odds"] = row.get("_odds")
            twin["_live"] = row.get("_live") or twin.get("_live")
            twin.setdefault("_fetched", row.get("_fetched"))
        for k, v in row.items():
            if k.startswith(("_hl_", "_af_")) and v is not None:
                twin.setdefault(k, v)
    rows = [x for group in kept.values() for x in group]
    rows.sort(key=lambda m: (m.get("_curated_order", 999), m.get("utcDate", ""),
                             (m.get("homeTeam") or {}).get("name", "")))
    return rows


def _source_tag_from_label(label):
    label = str(label or "")
    if "API Ninjas" in label:
        return "api_ninjas"
    if "Highlightly" in label and "API-Football" not in label:
        return "highlightly"
    if "API-Football" in label:
        return "af"
    if label.startswith("football-data.org"):
        return "fdorg"
    return None


def _complete_missing_leagues(dt, existing_rows, time_budget=90.0):
    """Toplu sorguda olmayan her lig için TEK, ucuz bir Highlightly sorgusu (kota yakmaz)."""
    if not (HIGHLIGHTLY_KEY or RAPIDAPI_KEY):
        return []
    have = {r.get("_curated_key") for r in existing_rows}
    out, started = [], time.time()
    for spec in _CURATED_LEAGUE_SPECS:
        if spec["key"] in have or spec["key"] in _ESPN_CODES or spec["key"] == "de_3liga":
            continue  # anahtarsız kaynaklar bu ligi zaten sorguladı
        if time.time() - started > time_budget:
            break
        hl_name = {"au_aleague": "A-League", "tr_superlig": "Süper Lig", "tr_1lig": "1. Lig", "tr_2lig": "2. Lig",
                   "ch_superleague": "Super League"}.get(spec["key"], spec["name"])
        rows = highlightly_fixtures(HIGHLIGHTLY_KEY or RAPIDAPI_KEY, dt, _rapid_key=RAPIDAPI_KEY,
                                    league_name=hl_name, country_name=spec["country"])
        for r in rows:
            marked = _mark_curated_fixture(dict(r))
            if marked and marked["_curated_key"] == spec["key"] and marked.get("status") in ("SCHEDULED", "POSTPONED"):
                out.append(marked)
    return out


def get_matches_for_selection(af_key, sel_all_leagues, sel_af_id, sel_season_year,
                               sel_code, dt, lim, league_index=None,
                               league_name=None, country_name=None,
                               highlightly_id=None, ninjas_code=None):
    """
    Öncelik: Highlightly + API Ninjas, uygun/aktifse API-Football ve football-data.org.
    API-Football hesabı askıya alındıysa tekrar denenmez; diğer kaynaklar devam eder.
    Sofascore 403/bot korumasına bağımlılık yoktur.
    """
    _PROVIDER_DIAGNOSTICS.clear()

    # Tüm hedef ligler: her kaynağı bağımsız dene; askıya alınmış API-Football'ı atla.
    if sel_all_leagues:
        hl_rows, af_rows, ninja_rows = [], [], []

        if HIGHLIGHTLY_KEY or RAPIDAPI_KEY:
            try:
                hl_rows = highlightly_fixtures(
                    HIGHLIGHTLY_KEY or RAPIDAPI_KEY, dt, league_id=None,
                    _rapid_key=RAPIDAPI_KEY
                )
                hl_rows = [m for m in hl_rows if m.get("status") in ("SCHEDULED", "POSTPONED")]
                if not hl_rows and not any(str(d.get("provider", "")).startswith("Highlightly")
                                           for d in _PROVIDER_DIAGNOSTICS):
                    _record_provider_diagnostic(
                        "Highlightly", "önbellekten boş sonuç",
                        "Son 90 sn içindeki boş/hatalı yanıt saklanmış olabilir — 'Önbelleği temizle ve yeniden çek' deneyin")
            except Exception as exc:
                _record_provider_diagnostic("Highlightly tüm ligler", type(exc).__name__)
        else:
            _record_provider_diagnostic("Highlightly", "anahtar bulunamadı")

        if af_key and not _af_is_suspended(af_key):
            try:
                raw_all = af_fixtures_by_date(af_key, dt)
            except Exception as exc:
                raw_all = []
                _record_provider_diagnostic("API-Football tüm ligler", type(exc).__name__)
            raw_all = [fx for fx in raw_all
                       if (fx.get("fixture", {}) or {}).get("status", {}).get("short")
                       in ("NS", "TBD", "PST")]
            af_rows = [af_normalize_fixture(fx) for fx in raw_all]
        elif af_key:
            _record_provider_diagnostic("API-Football", "hesap askıda — atlandı")

        # API Ninjas tüm lig endpoint'i sunmaz; yalnızca desteklediği hedef yarışmaları
        # tek tek sorgula. Normalizasyonda lig kodu da iletilir ki küratörlü filtre
        # her maçı doğru lig/ülkeyle eşleştirebilsin.
        ninjas_codes = []
        for spec in _CURATED_LEAGUE_SPECS:
            code = _CURATED_NINJAS_CODES.get(spec["key"])
            if code and code not in ninjas_codes:
                ninjas_codes.append(code)
        if API_NINJAS_KEY:
            for code in ninjas_codes:
                try:
                    rows = ninjas_fixtures(API_NINJAS_KEY, code, dt)
                except Exception as exc:
                    rows = []
                    _record_provider_diagnostic("API Ninjas", type(exc).__name__, code)
                ninja_rows.extend(rows)
            if not ninja_rows and not any(d.get("provider") == "API Ninjas" for d in _PROVIDER_DIAGNOSTICS):
                _record_provider_diagnostic(
                    "API Ninjas", "önbellekten boş sonuç",
                    "Son 90 sn içindeki boş/hatalı yanıt saklanmış olabilir — 'Önbelleği temizle ve yeniden çek' deneyin")
        else:
            _record_provider_diagnostic("API Ninjas", "anahtar bulunamadı")

        # Üç sağlayıcıdan gelen maçları tekilleştir; her maç kendi kaynak ID'sini
        # ve kendi kaynak işaretini korur (form/H2H başka API ID'siyle karışmaz).
        combined = _merge_curated_fixture_rows(af_rows + ninja_rows, hl_rows)
        # Toplu sorgu bazı ligleri kaçırdıysa eksik ligleri tek tek (tek lig akışıyla) tamamla.
        _open = ("SCHEDULED", "POSTPONED")
        espn_rows = [m for m in espn_day(dt, [x["key"] for x in _CURATED_LEAGUE_SPECS]) if m["status"] in _open]
        open_rows = [m for m in openliga_day(dt) if m["status"] in _open]
        combined = _merge_curated_fixture_rows(combined, espn_rows + open_rows)
        extra_labels = (["ESPN"] if espn_rows else []) + (["OpenLigaDB"] if open_rows else [])
        if not af_rows:  # API-Football toplu sorgusu boşsa eksik ligleri tek tek dene
            extra_rows = _complete_missing_leagues(dt, combined)
            if extra_rows:
                combined = _merge_curated_fixture_rows(combined, extra_rows)
                extra_labels.append("Highlightly")
        if combined:
            source_names = []
            if af_rows and not _af_is_suspended(af_key): source_names.append("API-Football")
            if hl_rows: source_names.append("Highlightly")
            if ninja_rows: source_names.append("API Ninjas")
            for _lbl in extra_labels:
                for _nm in ("API-Football", "Highlightly", "API Ninjas", "football-data.org", "ESPN", "OpenLigaDB"):
                    if _nm in _lbl and _nm not in source_names:
                        source_names.append(_nm)
            return combined[:lim], "ÇOKLU KAYNAK: " + " + ".join(source_names), None, {}

        # Son çare: mevcut football-data.org entegrasyonu (tüm ücretsiz yarışmalar tek istekte).
        if FD_KEY:
            try:
                fd_raw = (fd_get("/matches", {"dateFrom": dt, "dateTo": dt,
                                              "status": "SCHEDULED,TIMED,POSTPONED"}) or {}).get("matches", [])
                fd_rows = []
                for fx in fd_raw:
                    comp = fx.get("competition") or {}
                    row = dict(fx)
                    row["_league_name"] = comp.get("name", "")
                    row["_league_country"] = (fx.get("area") or comp.get("area") or {}).get("name", "")
                    fd_rows.append(row)
                fd_combined = _merge_curated_fixture_rows(fd_rows, [])
                _record_provider_diagnostic("football-data.org", "başarılı" if fd_combined else "HTTP 200 / boş sonuç",
                                            f"{len(fd_combined)} hedef lig maçı")
                if fd_combined:
                    return fd_combined[:lim], "football-data.org (tüm ligler — yedek)", None, {}
            except Exception as exc:
                _record_provider_diagnostic("football-data.org", type(exc).__name__)

        hint = (
            "Seçili tarih için hedef liglerden maç alınamadı. Bu, mutlaka o gün maç olmadığı anlamına gelmez.\n"
            + _provider_diagnostic_text()
            + "\n\nAPI-Football hesabı askıya alınmışsa kod bu kaynağı tekrar tekrar çağırmaz; "
              "Highlightly ve API Ninjas bağımsız denenir."
        )
        return [], "Kaynaklardan sonuç alınamadı", hint, {}

    # Lig ID'si listelenememişse API-Football'dan tam ad + ülke ile çözümle.
    resolved_af_id = sel_af_id
    resolved_season = sel_season_year
    if not resolved_af_id and af_key and league_name and country_name and not _af_is_suspended(af_key):
        resolved_af_id, resolved_season = af_lookup_league(af_key, league_name, country_name, dt)
    elif af_key and _af_is_suspended(af_key):
        _record_provider_diagnostic("API-Football", "hesap askıda — atlandı")

    if af_key and resolved_af_id and not _af_is_suspended(af_key):
        day = [fx for fx in af_fixtures_by_date(af_key, dt)
               if (fx.get("league") or {}).get("id") == resolved_af_id
               and fx["fixture"]["status"]["short"] in ("NS", "TBD", "PST")]
        if day:
            return [af_normalize_fixture(fx) for fx in day[:lim]], "API-Football", None, {}

    # 1) API-Football: sezonlu, sezonsuz ve tarih aralıklı sorgu.
    if af_key and resolved_af_id and not _af_is_suspended(af_key):
        seasons_to_try = []
        for value in (resolved_season, int(str(dt)[:4]), int(str(dt)[:4]) - 1):
            if value and value not in seasons_to_try:
                seasons_to_try.append(value)
        for season in seasons_to_try:
            raw = af_fixtures_by_date(af_key, dt, league_id=resolved_af_id, season=season)
            raw = [fx for fx in raw
                   if (fx.get("fixture", {}) or {}).get("status", {}).get("short")
                   in ("NS", "TBD", "PST")]
            if raw:
                return [af_normalize_fixture(fx) for fx in raw[:lim]], "API-Football", None, {}
        raw = af_fixtures_by_date(af_key, dt, league_id=resolved_af_id)
        raw = [fx for fx in raw
               if (fx.get("fixture", {}) or {}).get("status", {}).get("short")
               in ("NS", "TBD", "PST")]
        if raw:
            return [af_normalize_fixture(fx) for fx in raw[:lim]], "API-Football (sezonsuz)", None, {}
        raw = af_fixtures_by_range(af_key, resolved_af_id, dt, dt)
        raw = [fx for fx in raw
               if (fx.get("fixture", {}) or {}).get("status", {}).get("short")
               in ("NS", "TBD", "PST")]
        if raw:
            return [af_normalize_fixture(fx) for fx in raw[:lim]], "API-Football (tarih aralığı)", None, {}
    elif af_key and not _af_is_suspended(af_key):
        _record_provider_diagnostic("API-Football", "lig ID çözümlenemedi", f"{league_name} / {country_name}")

    # 2) Highlightly: ID varsa önce ID, yoksa isim + ülke; ID sorgusu boşsa isimle bir kez daha dene.
    if HIGHLIGHTLY_KEY or RAPIDAPI_KEY:
        hl_attempts = []
        if highlightly_id:
            hl_attempts.append((highlightly_id, None, None))
        if league_name:
            spec_for_hl = _curated_spec_for_league(league_name, country_name or "")
            name_terms = [league_name]
            if spec_for_hl:
                name_terms.extend([spec_for_hl.get("name", "")] + list(spec_for_hl.get("aliases", [])))
            seen_names = set()
            for term in name_terms:
                term = str(term or "").strip()
                if term and _league_search_key(term) not in seen_names:
                    seen_names.add(_league_search_key(term))
                    hl_attempts.append((None, term, country_name))
        seen = set()
        for hl_id, hl_name, hl_country in hl_attempts:
            signature = (hl_id, hl_name, hl_country)
            if signature in seen:
                continue
            seen.add(signature)
            try:
                hl_rows = highlightly_fixtures(
                    HIGHLIGHTLY_KEY or RAPIDAPI_KEY, dt, league_id=hl_id,
                    _rapid_key=RAPIDAPI_KEY, league_name=hl_name, country_name=hl_country
                )
                if hl_id:
                    hl_rows = [m for m in hl_rows if str(m.get("_hl_league_id")) == str(hl_id)]
                elif hl_name:
                    requested = _league_search_key(hl_name)
                    wanted_country = _league_search_key(hl_country)
                    hl_rows = [m for m in hl_rows
                               if _league_search_key(m.get("_hl_league_name")) == requested
                               and (not wanted_country or _league_search_key(m.get("_hl_country")) == wanted_country)]
                hl_rows = [m for m in hl_rows if m.get("status") in ("SCHEDULED", "POSTPONED")]
                if hl_rows:
                    return hl_rows[:lim], "Highlightly", None, {}
            except Exception as exc:
                _record_provider_diagnostic("Highlightly fikstür", type(exc).__name__)

    # 3) API Ninjas: lig kodu, tarih parametresiyle resmi endpoint'e gönderilir.
    resolved_ninjas_code = ninjas_code
    if not resolved_ninjas_code and league_name and country_name:
        spec = _curated_spec_for_league(league_name, country_name)
        if spec:
            resolved_ninjas_code = _CURATED_NINJAS_CODES.get(spec["key"])
    if API_NINJAS_KEY and resolved_ninjas_code:
        ninja_rows = ninjas_fixtures(API_NINJAS_KEY, resolved_ninjas_code, dt)
        ninja_rows = [m for m in ninja_rows if m.get("status") in ("SCHEDULED", "POSTPONED")]
        if ninja_rows:
            return ninja_rows[:lim], "API Ninjas", None, {}

    # 4) football-data.org sadece bilinen yarışma kodu varsa son yedek.
    resolved_fd_code = sel_code
    if not resolved_fd_code and league_name and country_name:
        spec = _curated_spec_for_league(league_name, country_name)
        if spec:
            resolved_fd_code = _CURATED_FD_CODES.get(spec["key"])
    if resolved_fd_code:
        try:
            fd_rows = api_matches(resolved_fd_code, dt, lim)
            if fd_rows:
                _record_provider_diagnostic("football-data.org", "başarılı", f"{len(fd_rows)} maç")
                return fd_rows[:lim], "football-data.org", None, {}
            _record_provider_diagnostic("football-data.org", "boş sonuç", resolved_fd_code)
        except Exception as exc:
            _record_provider_diagnostic("football-data.org", type(exc).__name__)

    # 5) Anahtarsız kaynaklar
    spec = _curated_spec_for_league(league_name or "", country_name or "")
    _key = spec["key"] if spec else None
    for rows, label in ((espn_day(dt, [_key]), "ESPN"), (openliga_day(dt) if _key == "de_3liga" else [], "OpenLigaDB")):
        rows = [m for m in rows if m["status"] in ("SCHEDULED", "POSTPONED")]
        if rows:
            return rows[:lim], label, None, {}

    hint = (
        f"{dt} tarihinde {league_name or 'seçilen lig'} için maç bulunamadı veya veri kaynaklarından veri alınamadı. "
        "Sofascore 403 hatası artık zorunlu kaynak değil; diğer kaynaklar bağımsız deneniyor.\n\n"
        + _provider_diagnostic_text()
        + "\n\nNot: API-Football ve Highlightly tarih sorgularında Europe/Istanbul kullanılır. "
        "Sağlayıcının paketinde ilgili lig/tarih kapsamı yoksa sonuç boş dönebilir."
    )
    return [], "Kaynaklardan sonuç alınamadı", hint, {}


def get_team_matches_dispatch(af_key, team_id, n, source):
    """
    KRİTİK: 'source' ("af" | "sofa" | "fdorg") maçın hangi API'den
    geldiğini belirtir. ID uzayı karışmasın diye — team_id her zaman o
    KAYNAĞA ait bir ID'dir, farklı bir kaynağın fonksiyonuna asla
    verilmez (önceki hatanın tekrarını önler).
    """
    if source == "espn":
        return espn_team_matches(team_id)[:n]
    if source == "openliga":
        return []
    if source == "af" and af_key:
        raw = af_team_fixtures(af_key, team_id, n)
        norm = [af_normalize_fixture(fx) for fx in raw]
        norm.sort(key=lambda m: m.get("utcDate", ""), reverse=True)
        return norm[:n]
    if source == "highlightly" and (HIGHLIGHTLY_KEY or RAPIDAPI_KEY):
        return highlightly_lastfive(HIGHLIGHTLY_KEY or RAPIDAPI_KEY, team_id, RAPIDAPI_KEY)
    if source == "api_ninjas" and API_NINJAS_KEY:
        return ninjas_team_matches(API_NINJAS_KEY, team_id, n)
    if source == "sofa":
        raw = sofascore_team_last_events(team_id, n)
        norm = [sofascore_normalize_event(e) for e in raw]
        norm.sort(key=lambda m: m.get("utcDate", ""), reverse=True)
        return norm[:n]
    return api_team_matches(team_id, n)


def get_h2h_dispatch(af_key, source, team1_id, team2_id, mid, n):
    """Aynı ID-uzayı düzeltmesi — bkz. get_team_matches_dispatch."""
    if source in ("espn", "openliga"):
        return []  # bu kaynakların ID'leri başka sağlayıcıya gönderilmez
    if source == "af" and af_key:
        raw = af_h2h_fixtures(af_key, team1_id, team2_id, n)
        norm = [af_normalize_fixture(fx) for fx in raw]
        norm.sort(key=lambda m: m.get("utcDate", ""), reverse=True)
        return norm[:n]
    if source == "highlightly" and (HIGHLIGHTLY_KEY or RAPIDAPI_KEY):
        return highlightly_h2h(HIGHLIGHTLY_KEY or RAPIDAPI_KEY, team1_id, team2_id, RAPIDAPI_KEY)[:n]
    if source == "api_ninjas" and API_NINJAS_KEY:
        return ninjas_h2h(API_NINJAS_KEY, team1_id, team2_id, n)
    if source == "sofa":
        raw = sofascore_h2h_matches(mid, n)
        norm = [sofascore_normalize_event(e) for e in raw]
        norm.sort(key=lambda m: m.get("utcDate", ""), reverse=True)
        return norm[:n]
    return api_h2h(mid, n)


def get_standings_dispatch(af_key, source, sel_af_id, sel_season_year, sel_code,
                           sofa_meta=None, highlightly_id=None, ninjas_code=None):
    """Kaynak bazlı puan durumu; sağlayıcılar arası takım ID'leri karıştırılmaz."""
    if source in ("espn", "openliga"):
        return []  # bu kaynakların ID'leri başka sağlayıcıya gönderilmez
    if source == "af" and af_key and sel_af_id:
        return af_standings_norm(af_key, sel_af_id, sel_season_year)
    if source == "highlightly" and highlightly_id and (HIGHLIGHTLY_KEY or RAPIDAPI_KEY):
        return highlightly_standings(HIGHLIGHTLY_KEY or RAPIDAPI_KEY, highlightly_id,
                                     sel_season_year or date.today().year, RAPIDAPI_KEY)
    if source == "api_ninjas" and ninjas_code and API_NINJAS_KEY:
        return ninjas_standings(API_NINJAS_KEY, ninjas_code, sel_season_year)
    if source == "sofa" and sofa_meta:
        return sofascore_standings(sofa_meta.get("sofa_tournament_id"), sofa_meta.get("sofa_season_id"))
    # Provider-specific team IDs must never be passed to football-data.org.
    if source in ("highlightly", "api_ninjas"):
        return []
    if sel_code and not str(sel_code).startswith(("HL:", "NINJAS:")):
        return api_standings(sel_code)
    return []


def get_scorers_dispatch(af_key, source, sel_af_id, sel_season_year, sel_code, sofa_meta=None):
    """Aynı ID-uzayı düzeltmesi — kaynak ne ise SADECE o kaynak kullanılır."""
    if source in ("espn", "openliga"):
        return []  # bu kaynakların ID'leri başka sağlayıcıya gönderilmez
    if source == "af" and af_key and sel_af_id:
        return af_topscorers_norm(af_key, sel_af_id, sel_season_year)
    if source == "sofa" and sofa_meta:
        return sofascore_topscorers(sofa_meta.get("sofa_tournament_id"), sofa_meta.get("sofa_season_id"))
    # Highlightly / API Ninjas maç takım ID'leri fd.org scorers endpoint'ine ait değildir.
    if source in ("highlightly", "api_ninjas"):
        return []
    if sel_code:
        return api_scorers(sel_code)
    return []


# ══════════════════════════════════════════════════════════════════
# LİG GEÇMİŞİ — lig başına tek indirme ile form + gerçek İY skorları
# ══════════════════════════════════════════════════════════════════
_CSV_HT = {"tr_superlig":"T1","eng_premier":"E0","eng_championship":"E1","eng_leagueone":"E2","eng_leaguetwo":"E3",
 "eng_national":"EC","sco_premiership":"SC0","sco_champ":"SC1","de_bundesliga":"D1","de_bundesliga2":"D2",
 "it_seriea":"I1","it_serieb":"I2","es_laliga":"SP1","es_laliga2":"SP2","fr_ligue1":"F1","fr_ligue2":"F2",
 "nl_eredivisie":"N1","be_proleague":"B1","pt_primeira":"P1","gr_superleague":"G1"}
_CSV_FT = {"at_bundesliga":"AUT","dk_superliga":"DNK","ch_superleague":"SWZ","no_eliteserien":"NOR",
 "pl_ekstraklasa":"POL","ru_premier":"RUS","jp_j1":"JPN","cn_superleague":"CHN","se_allsvenskan":"SWE"}


def _hist_row(date_s, home, away, fh, fa, hh=None, ha=None, hid=None, aid=None):
    return {"status": "FINISHED", "utcDate": date_s,
            "homeTeam": {"id": hid, "name": home}, "awayTeam": {"id": aid, "name": away},
            "score": {"fullTime": {"home": fh, "away": fa}, "halfTime": {"home": hh, "away": ha}}}


def _int_or_none(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _csv_history(key):
    import io, csv, datetime as _dt
    today = date.today()
    start = today.year if today.month >= 7 else today.year - 1
    if key in _CSV_HT:
        urls = [f"https://www.football-data.co.uk/mmz4281/{y % 100:02d}{(y + 1) % 100:02d}/{_CSV_HT[key]}.csv"
                for y in (start, start - 1)]
    elif key in _CSV_FT:
        urls = [f"https://www.football-data.co.uk/new/{_CSV_FT[key]}.csv"]
    else:
        return []
    out = []
    for url in urls:
        try:
            r = requests.get(url, timeout=20)
        except requests.RequestException:
            continue
        if r.status_code != 200:
            continue
        text = r.content.decode("utf-8-sig", errors="replace")
        for x in csv.DictReader(io.StringIO(text)):
            d = None
            for fmt in ("%d/%m/%Y", "%d/%m/%y"):
                try:
                    d = _dt.datetime.strptime(x.get("Date", ""), fmt).date()
                    break
                except ValueError:
                    pass
            fh = _int_or_none(x.get("FTHG") or x.get("HG"))
            fa = _int_or_none(x.get("FTAG") or x.get("AG"))
            if d is None or fh is None or fa is None or (today - d).days > 550:
                continue
            out.append(_hist_row(d.isoformat(), x.get("HomeTeam") or x.get("Home"),
                                 x.get("AwayTeam") or x.get("Away"), fh, fa,
                                 _int_or_none(x.get("HTHG")), _int_or_none(x.get("HTAG"))))
    return out


@st.cache_data(ttl=21600, show_spinner=False)
def _history_fetch(tag, key, _af_key, _hl_id):
    """Tek kaynaktan lig geçmişi. Boş sonuçta hata fırlatır ki geçici hata önbelleğe alınmasın."""
    import datetime as _dt
    from concurrent.futures import ThreadPoolExecutor
    today = date.today()
    start = today.year if today.month >= 7 else today.year - 1
    rows = []
    if tag == "csv":
        rows = _csv_history(key)
    elif tag == "openliga":
        for season in (start, start - 1):
            rows += [m for m in _openliga_season(season) if m["status"] == "FINISHED"]
    elif tag == "espn":
        found, errors = {}, []

        def grab(dates):
            try:
                return _espn_scoreboard(key, *dates), None
            except Exception as exc:
                return [], exc
        for days in (60, 15):  # uzun aralık reddedilirse kısa aralıklarla dene
            spans = [((today - _dt.timedelta(days=days * i + days - 1)).strftime("%Y%m%d"),
                      (today - _dt.timedelta(days=days * i)).strftime("%Y%m%d")) for i in range(420 // days if days == 60 else 12)]
            with ThreadPoolExecutor(max_workers=4) as pool:
                for part, error in pool.map(grab, spans):
                    found.update({m["id"]: m for m in part if m["status"] == "FINISHED"})
                    if error: errors.append(error)
            if len(found) >= 30 or not errors:
                break
        rows = list(found.values())
        if not rows and errors:
            raise errors[0]
    elif tag == "af":
        for season in (today.year, today.year - 1):
            r = requests.get(f"{AF_BASE}/fixtures", headers={"x-apisports-key": _af_key},
                             params={"league": _CURATED_AF_IDS[key], "season": season}, timeout=30)
            payload = r.json() if r.status_code == 200 else {"errors": f"HTTP {r.status_code}"}
            if payload.get("errors"):
                raise LookupError(str(payload["errors"])[:160])
            rows += [m for m in map(af_normalize_fixture, payload.get("response") or []) if m["status"] == "FINISHED"]
            if len(rows) >= 100:
                break
    elif tag == "highlightly":
        for season in (today.year, today.year - 1):
            for offset in range(0, 500, 100):
                page = _hl_list(_hl_request("matches", {"leagueId": int(_hl_id), "season": season,
                                                        "limit": 100, "offset": offset}))
                rows += [m for m in map(_hl_normalize_match, page) if m["status"] == "FINISHED"]
                if len(page) < 100:
                    break
            if len(rows) >= 100:
                break
    if not rows:
        raise LookupError("boş")
    return rows


def _history_tags(key, hl_id):
    """Önce gerçek İY skoru veren ve kota harcamayan kaynaklar."""
    tags = []
    if key in _CSV_HT: tags.append("csv")
    if key == "de_3liga": tags.append("openliga")
    if AF_KEY_DEFAULT and key in _CURATED_AF_IDS and not _af_is_suspended(AF_KEY_DEFAULT): tags.append("af")
    if key in _ESPN_CODES: tags.append("espn")
    if key in _CSV_FT: tags.append("csv")
    if hl_id and (HIGHLIGHTLY_KEY or RAPIDAPI_KEY): tags.append("highlightly")
    return tags


def league_history(tag, key, hl_id=None):
    failed = st.session_state.setdefault("_hist_failed", set())
    if (tag, key) in failed or (tag, "*") in failed:
        return []
    try:
        return _history_fetch(tag, key, AF_KEY_DEFAULT, hl_id)
    except Exception as exc:
        failed.add((tag, key))
        if tag == "af" and any(x in str(exc).lower() for x in ("plan", "limit", "429", "token")):
            failed.add(("af", "*"))  # plan/kota hatası her ligde aynıdır; kalan istekleri harcama
        _record_provider_diagnostic(f"Geçmiş ({tag})", type(exc).__name__, f"{key} {str(exc)[:100]}")
        return []


def _team_tokens(name):
    import unicodedata
    t = str(name or "").replace("ı", "i").replace("ø", "o").replace("ł", "l")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower().replace("'", "")
    alias = {"nottm": "nottingham", "utd": "united", "weds": "wednesday", "man": "manchester",
             "ath": "athletic", "atletico": "athletic", "st": "saint", "sg": "saint germain", "psg": "paris saint germain",
             "mgladbach": "monchengladbach", "buyuksehyr": "basaksehir", "sp": "sporting", "munich": "munchen", "qpr": "queens park rangers", "wolves": "wolverhampton", "spurs": "tottenham"}
    words = " ".join(alias.get(w, w) for w in re.findall(r"[a-z0-9]+", t)).split()
    words = {"athletic club": "athletic bilbao", "sporting cp": "sporting lisbon",
             "paris fc": "parisfc"}.get(" ".join(words), " ".join(words)).split()
    return [w for w in words if w not in ("fc", "afc", "sc", "cf", "fk", "sk", "if", "bk", "ac", "as")]


def match_team_name(name, candidates):
    """Geçmiş veride takımı bulur; belirsizse None döner (yanlış takımla eşleştirmez)."""
    import difflib
    want = _team_tokens(name)
    table = {c: _team_tokens(c) for c in candidates if c}
    exact = [c for c, t in table.items() if t == want]
    if exact:
        return exact[0]
    def covers(a, b):
        return bool(a) and all(any(y.startswith(x) or x == y for y in b) for x in a)
    partial = [c for c, t in table.items() if covers(t, want) or covers(want, t)]
    if len(partial) == 1:
        return partial[0]
    joined = {" ".join(t): c for c, t in table.items()}
    close = difflib.get_close_matches(" ".join(want), list(joined), n=2, cutoff=0.84)
    return joined[close[0]] if len(close) == 1 else None


def team_history(rows, team_name, tid, source, before, n):
    """Takımın maçları; takım kimliği tid olarak yeniden yazılır."""
    names = {m[s]["name"] for m in rows for s in ("homeTeam", "awayTeam")}
    by_id = source is not None and any(tid in (m["homeTeam"]["id"], m["awayTeam"]["id"]) for m in rows)
    found = None if by_id else match_team_name(team_name, names)
    out = []
    for m in rows:
        if str(m.get("utcDate", ""))[:10] >= before:
            continue
        for side in ("homeTeam", "awayTeam"):
            if (by_id and m[side]["id"] == tid) or (found and m[side]["name"] == found):
                out.append(dict(m, **{side: dict(m[side], id=tid)}))
    out.sort(key=lambda m: m["utcDate"], reverse=True)
    return out[:n]


def _ht_count(rows):
    return sum(1 for m in rows if (m.get("score", {}).get("halfTime") or {}).get("home") is not None)


def _row_quality(rows):
    return min(len(rows), 5), min(_ht_count(rows), 5), len(rows)


def collect_match_history(key, hl_id, match, source, before, n, n_h2h):
    """İki takımın son maçları + aralarındaki maçlar + lig ortalaması.
    Kaynaklar sırayla denenir; iki takım için de 5 maç ve 5 gerçek İY skoru bulununca durur."""
    teams = [(match[x]["name"], match[x]["id"]) for x in ("homeTeam", "awayTeam")]
    best, h2h, averages = [[], []], [], None
    for tag in (_history_tags(key, hl_id) if key else []):
        rows = league_history(tag, key, hl_id)
        past = [m for m in rows if str(m.get("utcDate", ""))[:10] < before]
        if averages is None and len(past) >= 20:
            averages = tuple(sum(m["score"]["fullTime"][x] for m in past) / len(past) for x in ("home", "away"))
        for i, (name, tid) in enumerate(teams):
            found = team_history(rows, name, tid, source if tag == source else None, before, n)
            if _row_quality(found) > _row_quality(best[i]):
                best[i] = found
        mine = team_history(rows, teams[0][0], teams[0][1], source if tag == source else None, before, 200)
        pair = [m for m in mine if match_team_name(
            teams[1][0], [m[x]["name"] for x in ("homeTeam", "awayTeam") if m[x]["id"] != teams[0][1]])][:n_h2h]
        if len(pair) > len(h2h):
            h2h = pair
        if all(_row_quality(x)[:2] == (5, 5) for x in best):
            break
    return best, h2h, averages


def espn_team_rows(espn_id, tid, before, n):
    """Lig geçmişinde bulunamayan takım: ESPN'deki tüm turnuva maçları."""
    try:
        rows = espn_team_matches(espn_id)
    except Exception:
        return []
    return [dict(m, **{x: dict(m[x], id=tid) for x in ("homeTeam", "awayTeam") if m[x]["id"] == str(espn_id)})
            for m in rows if str(m["utcDate"])[:10] < before][:n]


def xg_from_odds(odds):
    """Gerçek 1X2 (varsa 2.5 Üst/Alt) oranlarına en iyi uyan gol beklentilerini bulur."""
    try:
        if not odds_provenance(odds.get("source", "")).get("is_real"):
            return None
        inv = [1 / float(odds[k]) for k in ("o1", "ox", "o2")]
    except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    target = [x / sum(inv) for x in inv]
    over, line = None, 2.5
    try:
        o, u = 1 / float(odds["o25_ov"]), 1 / float(odds["o25_un"])
        over = o / (o + u)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        if odds.get("line") in (1.5, 3.5) and odds.get("over") and odds.get("under"):
            o, u = 1 / float(odds["over"]), 1 / float(odds["under"])
            over, line = o / (o + u), odds["line"]
    h, a = market_xg(target[0], target[1], over if over is not None else float("nan"), line)
    return float(h[0]), float(a[0])


def fallback_xg(team_form, opponent_form, averages, is_home):
    """Formu olmayan takım için lig ortalaması; formu olan tarafın gerçek verisi kullanılır."""
    base = (averages or (1.45, 1.15))[0 if is_home else 1]
    values = [team_form.get("avg_gf") if team_form else base, opponent_form.get("avg_gc") if opponent_form else base]
    return round(max(0.25, min(4.5, sum(values) / 2)), 3)


# ══════════════════════════════════════════════════════════════════
# GELİŞMİŞ MODEL — takım gücü, oyun durumu, geri dönüş karakteri, kalibrasyon, piyasa
# Her parça geçmiş maçlarda sınanır; eski modeli geçemeyen parça KULLANILMAZ.
# ══════════════════════════════════════════════════════════════════
import numpy as np

_COMBOS = ("1/1", "1/X", "1/2", "X/1", "X/X", "X/2", "2/1", "2/X", "2/2")
_HT_EVENTS = ((2, 1), (1, 2), (2, 2))


def fit_ratings(rows, before, half_life=150.0, prior=5.0):
    """Rakibin gücünü hesaba katan hücum/savunma puanları (1.00 = lig ortalaması).
    rows: (gün numarası, ev, deplasman, ev golü, deplasman golü). Yakın maçlar daha ağırdır."""
    rows = [r for r in rows if r[0] < before]
    if len(rows) < 60:
        return None
    names = sorted({r[1] for r in rows} | {r[2] for r in rows})
    ix = {n: i for i, n in enumerate(names)}
    h, a = np.array([ix[r[1]] for r in rows]), np.array([ix[r[2]] for r in rows])
    gh, ga = np.array([r[3] for r in rows], float), np.array([r[4] for r in rows], float)
    w = 0.5 ** ((before - np.array([r[0] for r in rows], float)) / half_life)
    n = len(names)
    att, dfn = np.ones(n), np.ones(n)
    add = lambda i, v: np.bincount(i, weights=v, minlength=n)
    for _ in range(25):
        mh = (w * gh).sum() / (w * att[h] * dfn[a]).sum()
        ma = (w * ga).sum() / (w * att[a] * dfn[h]).sum()
        att = (add(h, w * gh) + add(a, w * ga) + prior) / (add(h, w * mh * dfn[a]) + add(a, w * ma * dfn[h]) + prior)
        dfn = (add(a, w * gh) + add(h, w * ga) + prior) / (add(a, w * mh * att[h]) + add(h, w * ma * att[a]) + prior)
    games = np.bincount(h, minlength=n) + np.bincount(a, minlength=n)
    return {"mh": mh, "ma": ma, "teams": {t: (att[i], dfn[i], int(games[i])) for t, i in ix.items()}}


def _recent_row(m, tid):
    """(attığı, yediği, İY attığı, İY yediği) — takımın gözünden."""
    ft, ht = m["score"]["fullTime"], m["score"].get("halfTime") or {}
    row = [ft.get("home"), ft.get("away"), ht.get("home"), ht.get("away")]
    return tuple(row if m["homeTeam"]["id"] == tid else (row[1], row[0], row[3], row[2]))


def rating_xg(ratings, home, away):
    t = (ratings or {}).get("teams", {})
    if home not in t or away not in t or min(t[home][2], t[away][2]) < 5:
        return None
    clip = lambda x: float(min(4.5, max(0.25, x)))
    return clip(ratings["mh"] * t[home][0] * t[away][1]), clip(ratings["ma"] * t[away][0] * t[home][1])


class Comebacks:
    """İlk yarıyı geride kapatıp kazanan / önde kapatıp kaybeden takımların sayımı."""

    def __init__(self):
        self.team, self.n, self.turned = {}, 0, 0

    def add(self, home, away, fh, fa, hh, ha):
        if hh == ha:
            return
        lead, trail = (home, away) if hh > ha else (away, home)
        turned = int((fa > fh) if hh > ha else (fh > fa))
        self.n += 1
        self.turned += turned
        for t, k in ((trail, 0), (lead, 2)):
            c = self.team.setdefault(t, [0, 0, 0, 0])
            c[k] += 1
            c[k + 1] += turned

    def factor(self, trailing, leading):
        """Geride kalan 'trailing' takımının maçı çevirme eğilimi (1.00 = ortalama, az veride 1'e çekilir)."""
        if self.n < 50:
            return 1.0
        rate = max(self.turned / self.n, 0.02)
        a, b = self.team.get(trailing, [0] * 4), self.team.get(leading, [0] * 4)
        return math.sqrt((a[1] + 1.5) / (a[0] * rate + 1.5) * (b[3] + 1.5) / (b[2] * rate + 1.5))


def _pmf(lam, n=9):
    lam = np.asarray(lam, float)[:, None]
    k = np.arange(n)
    p = np.exp(-lam) * lam ** k / np.array([math.factorial(int(x)) for x in k])
    return p / p.sum(1, keepdims=True)


def _diff(m):
    """Skor matrislerinden (N×9×9) gol farkı dağılımı: indeks 8 = fark 0."""
    return np.stack([np.trace(m, offset=-d, axis1=1, axis2=2) for d in range(-8, 9)], 1)


def batch_model(hx, ax, hh, ha, state=None, ht=None, combo=None, c21=1.0, c12=1.0):
    """compute_joint_score_model'in çok sayıda maç için hızlı eşdeğeri."""
    m1 = _pmf(hh)[:, :, None] * _pmf(ha)[:, None, :]
    for (i, j), f in (ht or {}).items():
        m1[:, i, j] *= f
    m1 /= m1.sum((1, 2), keepdims=True)
    d1, out = _diff(m1), {}
    for s, idx in (("2", range(0, 8)), ("X", (8,)), ("1", range(9, 17))):
        fh, fa = (state or {}).get(s, (1.0, 1.0))
        d2 = _diff(_pmf((hx - hh) * fh)[:, :, None] * _pmf((ax - ha) * fa)[:, None, :])
        cum = np.concatenate([np.zeros((len(d2), 1)), d2.cumsum(1)], 1)
        win = draw = lose = 0.0
        for i in idx:
            z = 16 - i  # ilk yarı farkı (i-8) ile toplamı 0 yapan ikinci yarı farkının indeksi
            lose, draw, win = lose + d1[:, i] * cum[:, z], draw + d1[:, i] * d2[:, z], win + d1[:, i] * (1 - cum[:, z + 1])
        out[s + "/1"], out[s + "/X"], out[s + "/2"] = win, draw, lose
    for k, f, c in (("2/1", (combo or {}).get("2/1", 1.0), c21), ("1/2", (combo or {}).get("1/2", 1.0), c12)):
        out[k] = out[k] * f * c
    total = sum(out.values())
    out = {k: v / total for k, v in out.items()}
    for e in _HT_EVENTS:
        out[e] = m1[:, e[0], e[1]]
    return out


_XG_GRID = None


def market_xg(p1, px, over=None, line=2.5):
    """Oran olasılıklarına en uygun gol beklentileri (dizi girdi)."""
    global _XG_GRID
    if _XG_GRID is None:
        g = np.arange(0.25, 4.01, 0.05)
        h, a = (x.ravel() for x in np.meshgrid(g, g, indexing="ij"))
        d = _diff(_pmf(h, 9)[:, :, None] * _pmf(a, 9)[:, None, :])
        t = h + a
        _XG_GRID = h, a, d[:, 9:].sum(1), d[:, 8], t
    h, a, home, draw, t = _XG_GRID
    ov = 1 - np.exp(-t) * sum(t ** k / math.factorial(k) for k in range(int(line) + 1))
    p1, px = np.atleast_1d(p1).astype(float), np.atleast_1d(px).astype(float)
    over = np.full(len(p1), np.nan) if over is None else np.atleast_1d(over).astype(float)
    best = np.empty(len(p1), int)
    for i in range(0, len(p1), 400):
        q = slice(i, i + 400)
        err = ((home - p1[q, None]) ** 2 + (draw - px[q, None]) ** 2
               + ((1 - home - draw) - (1 - p1[q, None] - px[q, None])) ** 2 + np.nan_to_num((ov - over[q, None]) ** 2))
        best[q] = err.argmin(1)
    return h[best], a[best]


def _training_table(seasons=3):
    """football-data.co.uk liglerinde her maçı YALNIZCA önceki maçlarla tahmin eder."""
    import datetime as _dt
    from collections import defaultdict, deque
    from concurrent.futures import ThreadPoolExecutor
    jobs = [(c, s) for c in _CSV_HT.values() for s in SEASON_CODES[:seasons]]
    with ThreadPoolExecutor(max_workers=8) as pool:
        loaded = dict(zip(jobs, pool.map(lambda j: fetch_season_csv(*j), jobs)))
    out = []
    for code in _CSV_HT.values():
        rows = []
        for s in SEASON_CODES[:seasons]:
            for x in loaded[(code, s)]:
                d = None
                for fmt in ("%d/%m/%Y", "%d/%m/%y"):
                    try:
                        d = _dt.datetime.strptime(x.get("Date") or "", fmt).date().toordinal()
                        break
                    except ValueError:
                        pass
                g = [_int_or_none(x.get(k)) for k in ("FTHG", "FTAG", "HTHG", "HTAG")]
                if d is None or None in g or not x.get("HomeTeam") or not x.get("AwayTeam"):
                    continue
                odds = [_safe_float(x.get(k)) for k in ("B365H", "B365D", "B365A", "B365>2.5", "B365<2.5", "MaxH", "MaxD", "MaxA", "Max>2.5", "Max<2.5")]
                rows.append((d, x["HomeTeam"], x["AwayTeam"], *g, odds))
        rows.sort(key=lambda r: r[0])
        recent, back = defaultdict(lambda: deque(maxlen=10)), Comebacks()
        ratings, fitted, pending, elo = None, -99, [], {}
        for i, (d, h, a, fh, fa, hh, ha, odds) in enumerate(rows):
            if pending and pending[0][0] < d:  # aynı günün sonuçları birbirine sızmasın
                for r in pending:
                    m = _hist_row("", r[1], r[2], *r[3:7], r[1], r[2])
                    recent[r[1]].appendleft(m)
                    recent[r[2]].appendleft(m)
                    back.add(*r[1:7])
                elo = fit_elo(pending, elo)
                pending = []
            if d - fitted >= 14:
                ratings, fitted = fit_ratings([r[:5] for r in rows[:i]], d), d
            pending.append(rows[i])
            if min(len(recent[h]), len(recent[a])) < 5:
                continue
            fo, fd = parse_form(list(recent[h]), h), parse_form(list(recent[a]), a)
            x1, x2, r = calc_xg(fo, fd, True), calc_xg(fd, fo, False), rating_xg(ratings, h, a)
            if None in (x1, x2, r):
                continue
            n = min(fo["ht_n"], fd["ht_n"])
            inv = [1 / o if o and o > 1 else np.nan for o in odds]
            s, t = sum(inv[:3]), sum(inv[3:5])
            out.append((d, x1, x2, *r, (fo["ht_avg_gf"] + fd["ht_avg_gc"]) / 2, (fd["ht_avg_gf"] + fo["ht_avg_gc"]) / 2,
                        min(0.70, n / (n + 6.0)), back.factor(h, a), back.factor(a, h),
                        inv[0] / s, inv[1] / s, inv[3] / t, fh, fa, hh, ha,
                        elo.get(h, 1500.0) - elo.get(a, 1500.0), *(o if o and o > 1 else np.nan for o in odds)))
    return np.array(sorted(out), float)


def evaluate_engine(T):
    """Zaman sırasıyla: ilk %50 öğren, %25 seç, son %25 dürüst karşılaştır."""
    d, f1, f2, r1, r2, e1, e2, bw, c21, c12, p1, px, ov, fh, fa, hh, ha = T.T[:17]
    N = len(T)
    A, B, C = np.arange(N) < N * .5, (np.arange(N) >= N * .5) & (np.arange(N) < N * .75), np.arange(N) >= N * .75
    res = lambda x, y: np.where(x > y, "1", np.where(x < y, "2", "X"))
    actual = np.char.add(np.char.add(res(hh, ha), "/"), res(fh, fa))
    final = res(fh, fa)

    def xg(w, market=None, keep=1.0):
        x, y = f1 * (1 - w) + r1 * w, f2 * (1 - w) + r2 * w
        if market is not None:
            x, y = (np.where(np.isnan(m), v, v * keep + m * (1 - keep)) for v, m in ((x, market[0]), (y, market[1])))
        ht = lambda e, v: np.clip(e * bw + v * HT_GOAL_SHARE * (1 - bw), 0.05, v * 0.65)
        return x, y, ht(e1, x), ht(e2, y)
    ll = lambda p: -np.log(np.clip(p, 1e-9, 1))

    def score(out, mask):
        p3 = {r: sum(out[f"{s}/{r}"] for s in "1X2") for r in "1X2"}
        one = ll(np.choose([("1X2").index(x) for x in final], [p3[r] for r in "1X2"]))
        nine = ll(np.choose([_COMBOS.index(x) for x in actual], [out[k] for k in _COMBOS]))
        ev = sum(np.where((hh == i) & (ha == j), ll(out[(i, j)]), ll(1 - out[(i, j)])) for i, j in _HT_EVENTS)
        return {"ms": one[mask].mean(), "iyms": nine[mask].mean(), "iy": ev[mask].mean()}
    total = lambda s: s["ms"] + s["iyms"] + s["iy"]

    def fit_state(w, mask):
        x, y, a, b = xg(w)
        out = {}
        for s in "1X2":
            k = mask & (res(hh, ha) == s)
            out[s] = (float(((fh - hh)[k].sum() + 50) / ((x - a)[k].sum() + 50)),
                      float(((fa - ha)[k].sum() + 50) / ((y - b)[k].sum() + 50)))
        return out

    def fit_cal(w, state, char, mask):
        o = batch_model(*xg(w), state, c21=c21 if char else 1.0, c12=c12 if char else 1.0)
        ratio = lambda hit, p: float(np.clip((hit[mask].sum() + 20) / (p[mask].sum() + 20), 0.5, 2.0))
        return ({e: ratio((hh == e[0]) & (ha == e[1]), o[e]) for e in _HT_EVENTS},
                {k: ratio(actual == k, o[k]) for k in ("2/1", "1/2")})
    w = min((0.0, .25, .5, .75, 1.0), key=lambda v: score(batch_model(*xg(v)), B)["ms"])
    best, pick = total(score(batch_model(*xg(w)), B)), (None, False, None)
    for use_state in (False, True):
        state = fit_state(w, A) if use_state else None
        for char in (False, True):
            for cal in (None, fit_cal(w, state, char, A)):
                ht, combo = cal or (None, None)
                v = total(score(batch_model(*xg(w), state, ht, combo, c21 if char else 1.0, c12 if char else 1.0), B))
                if v < best - 1e-5:
                    best, pick = v, (state, char, cal)
    state, char, cal = pick
    run = lambda x: batch_model(*x, state, *(cal or (None, None)), c21 if char else 1.0, c12 if char else 1.0)
    old, new = score(batch_model(*xg(0.0)), C), score(run(xg(w)), C)
    use = total(new) < total(old) and (w > 0 or any(pick))
    ok = ~np.isnan(p1)
    keep, market_gain = 1.0, None
    if (ok & C).sum() >= 200:
        mk = np.full((2, N), np.nan)
        mk[0, ok], mk[1, ok] = market_xg(p1[ok], px[ok], ov[ok])
        base = run if use else (lambda x: batch_model(*x))
        wb = w if use else 0.0
        k = min((1.0, .75, .5, .25, 0.0), key=lambda v: score(base(xg(wb, mk, v)), B & ok)["ms"])
        before, after = score(base(xg(wb)), C & ok), score(base(xg(wb, mk, k)), C & ok)
        if after["ms"] < before["ms"]:
            keep, market_gain = k, (before["ms"], after["ms"])
    full = np.ones(N, bool)
    if use:
        state = fit_state(w, full) if state else None
        cal = fit_cal(w, state, char, full) if cal else None
    o = run(xg(w)) if use else batch_model(*xg(0.0))
    table = [{"Olay": f"İY {e[0]}-{e[1]}", "Model %": o[e][C].mean() * 100, "Gerçekleşen %": ((hh == e[0]) & (ha == e[1]))[C].mean() * 100} for e in _HT_EVENTS]
    table += [{"Olay": f"İY/MS {k}", "Model %": o[k][C].mean() * 100, "Gerçekleşen %": (actual == k)[C].mean() * 100} for k in ("2/1", "1/2")]
    return {"use": bool(use), "w": float(w) if use else 0.0, "state": state if use else None, "char": bool(char and use),
            "ht": cal[0] if use and cal else None, "combo": cal[1] if use and cal else None, "keep": float(keep),
            "market_gain": market_gain, "old": old, "new": new, "n": N, "n_test": int(C.sum()), "table": table}


@st.cache_data(ttl=86400, show_spinner=False)
def train_engine(day):
    """Günde bir kez; veri alınamazsa hata fırlatır (önbelleğe alınmaz) ve eski model kullanılır."""
    T = _training_table()
    if len(T) < 800:
        raise LookupError(f"yetersiz geçmiş maç ({len(T)})")
    elo = train_elo(T)
    if elo:
        T[:, 3], T[:, 4] = elo_blend(T[:, 3], T[:, 4], T[:, 17], elo)
    P = evaluate_engine(T)
    P["elo"] = elo if P["w"] else None
    P["markets"] = evaluate_markets(T, P)
    P["value"] = evaluate_value(T, P)
    return P


def league_context(key, hl_id, before):
    """Lig geçmişinden takım güçleri, geri dönüş sayımları ve puan durumu."""
    best = []
    for tag in (_history_tags(key, hl_id) if key else []):
        rows = league_history(tag, key, hl_id)
        if not best or (_ht_count(rows) > len(rows) / 2, len(rows)) > (_ht_count(best) > len(best) / 2, len(best)):
            best = rows
        if len(best) >= 100 and _ht_count(best) > len(best) / 2:
            break
    day = date.fromisoformat(before)
    spring = key in ("no_eliteserien", "no_1div", "se_allsvenskan", "se_superettan", "jp_j1", "jp_j2", "kr_kleague1", "kr_k2", "cn_superleague")
    start = date(day.year, 1, 1) if spring else date(day.year if day.month >= 7 else day.year - 1, 7, 1)
    rows, back, table = [], Comebacks(), {}
    for m in best:
        ds = str(m.get("utcDate", ""))[:10]
        ft, ht = m["score"]["fullTime"], m["score"].get("halfTime") or {}
        if not ds or ds >= before or ft.get("home") is None or ft.get("away") is None:
            continue
        h, a, fh, fa = m["homeTeam"]["name"], m["awayTeam"]["name"], int(ft["home"]), int(ft["away"])
        rows.append((date.fromisoformat(ds).toordinal(), h, a, fh, fa))
        if ht.get("home") is not None and ht.get("away") is not None:
            back.add(h, a, fh, fa, int(ht["home"]), int(ht["away"]))
        if ds >= start.isoformat():
            for t, x, y in ((h, fh, fa), (a, fa, fh)):
                c = table.setdefault(t, [0, 0, 0])
                c[0] += 3 if x > y else int(x == y)
                c[1] += x - y
                c[2] += 1
    order = sorted(table, key=lambda t: (-table[t][0], -table[t][1]))
    return {"ratings": fit_ratings(rows, day.toordinal()), "elo": fit_elo(sorted(rows)), "back": back, "table": table, "order": order,
            "names": {r[i] for r in rows for i in (1, 2)}}


def table_note(ctx, team):
    if not team or team not in ctx["table"] or len(ctx["order"]) < 8:
        return None
    pos, pts = ctx["order"].index(team) + 1, ctx["table"][team][0]
    lead, low = ctx["table"][ctx["order"][0]][0], ctx["table"][ctx["order"][-3]][0]
    return f"{pos}. sıra, {pts} puan ({ctx['table'][team][2]} maç) · liderle fark {lead - pts} · sondan 3. sırayla fark {pts - low}"


def engine_adjust(P, ctx, home, away):
    """compute_joint_score_model için düzeltmeler; model geçmişte daha iyi çıkmadıysa None."""
    if not P or not P.get("use"):
        return None
    combo = dict(P.get("combo") or {"2/1": 1.0, "1/2": 1.0})
    if P.get("char") and ctx and home and away:
        combo["2/1"] *= ctx["back"].factor(home, away)
        combo["1/2"] *= ctx["back"].factor(away, home)
    return {"state": P.get("state"), "ht": P.get("ht"), "combo": combo}


def render_model_card(P):
    st.markdown("#### Yeni model eskisinden iyi mi?")
    if not P:
        st.info("Model henüz sınanmadı. Maçları çektiğinde otomatik sınanır; geçmiş veri alınamazsa eski model kullanılır.")
        return
    better = lambda k: P["new"][k] < P["old"][k]
    if P["use"]:
        st.success(f"Yeni model kullanılıyor: hiç görmediği {P['n_test']} maçta eski modelden daha iyi tahmin etti.")
    else:
        st.warning(f"Eski model kullanılıyor: yeni model {P['n_test']} maçlık sınavda daha iyi çıkmadı.")
    st.dataframe(pd.DataFrame([{"Tahmin": n, "Eski model hatası": round(P["old"][k], 4), "Yeni model hatası": round(P["new"][k], 4),
                                "Sonuç": "✅ daha iyi" if better(k) else "➖ daha iyi değil"}
                               for n, k in (("Maç sonucu", "ms"), ("İY/MS", "iyms"), ("İY 2-1, 1-2, 2-2", "iy"))]),
                 hide_index=True, use_container_width=True)
    st.caption("Hata ne kadar küçükse tahmin o kadar iyi. Son sütun yalnızca modelin önceden görmediği maçlara dayanır.")
    parts = [("Elo", "açık" if P.get("elo") else None), ("Rakip gücü", f"%{P['w'] * 100:.0f} ağırlık" if P["w"] else None), ("Skora göre oyun", "açık" if P["state"] else None),
             ("Geri dönüş karakteri", "açık" if P["char"] else None), ("Yüzde düzeltme", "açık" if P["ht"] else None),
             ("Piyasa oranı", f"%{(1 - P['keep']) * 100:.0f} ağırlık" if P["keep"] < 1 else None)]
    stat_grid([(n, v or "kapalı") for n, v in parts])
    st.caption("Kapalı olan parçalar geçmiş maçlarda tahmini iyileştirmediği için kullanılmıyor.")
    k = P.get("markets")
    if k and k["n"]:
        st.markdown("#### Bankolar geçmişte tuttu mu?")
        text = f"Aynı yöntemle seçilen {k['n']} bankoda model %{k['model']:.1f} bekledi, gerçekte %{k['hit']:.1f} tuttu."
        (st.success if k["hit"] >= k["model"] - 2 else st.warning)(text)
        st.dataframe(pd.DataFrame(k["table"]).round(1), hide_index=True, use_container_width=True)
        st.caption("Bu sınavda form kanıtı, kadro ve piyasa kontrolleri yoktur; onların katkısını Takip sekmesindeki karne gösterecek.")
    with st.expander("Sürpriz yüzdeleri gerçekte tuttu mu?"):
        st.dataframe(pd.DataFrame(P["table"]).round(2), hide_index=True, use_container_width=True)


# ── Tahmin karnesi: her kupon maçtan önce kaydedilir, sonra sonuçlandırılır ──
_LEDGER_FILE = os.environ.get("KARNE_DOSYASI", "tahmin_karnesi.json")


def ledger_load():
    import json
    if "ledger" not in st.session_state:
        try:
            with open(_LEDGER_FILE, encoding="utf-8") as f:
                st.session_state["ledger"] = json.load(f)
        except (OSError, ValueError):
            st.session_state["ledger"] = []
    return st.session_state["ledger"]


def ledger_save(rows):
    import json
    try:
        with open(_LEDGER_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
        os.replace(_LEDGER_FILE + ".tmp", _LEDGER_FILE)
    except OSError:
        pass  # dosya yazılamazsa oturum boyunca tutulur; indirme düğmesi yine çalışır


def ledger_record(coupons, mdata, day, scope):
    """Başlamamış maçlardan kurulan kuponları kaydeder. Maçı başlamış eski kayıt değiştirilmez."""
    import datetime as _dt
    now = _dt.datetime.now(_dt.timezone.utc)
    info = {f"{d['match']['homeTeam']['name']} — {d['match']['awayTeam']['name']}": d for d in mdata.values()}
    rows = ledger_load()
    for kind, picks in coupons.items():
        if not picks:
            continue
        cid = f"{day}|{scope}|{kind}"
        old = next((r for r in rows if r["id"] == cid), None)
        if old and any((_match_datetime(p["utc"]) or now) <= now for p in old["picks"]):
            continue
        entry = {"id": cid, "day": day, "scope": scope, "kind": kind, "picks": []}
        for p in picks:
            d = info[p["match"]]
            m = d["match"]
            entry["picks"].append({"home": m["homeTeam"]["name"], "away": m["awayTeam"]["name"], "utc": m.get("utcDate", ""),
                                   "key": d.get("curated_key"), "pick": p["pick"], "pct": round(float(p["pct"]), 3),
                                   "odds": p.get("odds"), "res": None, "score": "",
                                   **({"player": p["player"], "event": p["event"]} if p.get("player") else {})})
        if old:
            rows[rows.index(old)] = entry
        else:
            rows.append(entry)
    ledger_save(rows)


def settle_pick(pick, fh, fa, hh=None, ha=None):
    """True tuttu, False tutmadı, None ilk yarı skoru gerekli ama bilinmiyor / tanınmayan bahis."""
    sign = lambda x, y: "1" if x > y else "2" if x < y else "X"
    ht = hh is not None and ha is not None
    if pick in ALL_MARKETS:
        kind, cond = ALL_MARKETS[pick][2], ALL_MARKETS[pick][4]
        return bool(cond(fh, fa)) if kind == "ft" else bool(cond(hh, ha)) if ht else None
    for mark, v in (("(1)", "1"), ("(X)", "X"), ("(2)", "2")):
        if pick.endswith(mark):
            return sign(fh, fa) == v
    m = re.match(r"Çifte Şans (1X|X2|12)", pick)
    if m:
        return sign(fh, fa) in m.group(1)
    m = re.match(r"(İlk Yarı )?(\d\.\d) (Üst|Alt)$", pick)
    if m:
        if m.group(1) and not ht:
            return None
        goals = (hh + ha) if m.group(1) else fh + fa
        return (goals > float(m.group(2))) == (m.group(3) == "Üst")
    if pick in ("MS KG VAR", "MS KG YOK"):
        return (fh > 0 and fa > 0) == pick.endswith("VAR")
    if pick == "6+ Gol":
        return fh + fa >= 6
    m = re.match(r"(İY|MS) (\d+)-(\d+)$", pick)
    if m:
        want = int(m.group(2)), int(m.group(3))
        if m.group(1) == "MS":
            return (fh, fa) == want
        return (hh, ha) == want if ht else None
    m = re.match(r"İY/MS ([12X])/([12X])$", pick)
    if m:
        return (sign(hh, ha), sign(fh, fa)) == m.groups() if ht else None
    if pick == "İY KG VAR / MS KG VAR":
        return hh > 0 and ha > 0 if ht else None
    return None


def ledger_settle():
    """Biten maçların sonuçlarını kaynaklardan bulur. Döner: (yeni sonuçlanan, hâlâ bekleyen)."""
    import datetime as _dt
    now = _dt.datetime.now(_dt.timezone.utc)
    rows, find, done, wait = ledger_load(), _result_finder(), 0, 0
    for r in rows:
        for p in r["picks"]:
            when = _match_datetime(p["utc"])
            if p["res"] is not None or not when or (now - when).total_seconds() < 6900:
                wait += p["res"] is None
                continue
            for m in find(p["home"], p["away"], p["utc"], p["key"]):
                if m["status"] in ("POSTPONED", "CANCELLED"):
                    p["res"], p["score"] = "iptal", "oynanmadı"
                    break
                if m["status"] != "FINISHED":
                    continue
                ft, ht = m["score"]["fullTime"], m["score"].get("halfTime") or {}
                if p.get("player"):
                    hit = settle_player(p)
                    if hit == "iptal":
                        p["res"], p["score"] = "iptal", "oyuncu oynamadı"
                        break
                else:
                    hit = settle_pick(p["pick"], ft["home"], ft["away"], ht.get("home"), ht.get("away"))
                if hit is not None:
                    p["res"] = "tuttu" if hit else "tutmadı"
                    p["score"] = f"{ft['home']}-{ft['away']}" + (f" (İY {ht['home']}-{ht['away']})" if ht.get("home") is not None else "")
                    break
            if p["res"] is None and (now - when).days >= 7:
                p["res"], p["score"] = "iptal", "sonuç bulunamadı"
            done += p["res"] is not None
            wait += p["res"] is None
    ledger_save(rows)
    return done, wait


def ledger_report(rows):
    """Kupon türüne göre: kaç kupon/seçim tuttu, model kaç bekliyordu, oran varsa düz bahis getirisi."""
    out = {}
    for r in rows:
        o = out.setdefault(r["kind"], {"Kupon türü": r["kind"], "kupon": 0, "tutan": 0, "seçim": 0, "hit": 0, "exp": 0.0, "bet": 0, "net": 0.0})
        live = [p for p in r["picks"] if p["res"] != "iptal"]
        if live and all(p["res"] for p in live):
            o["kupon"] += 1
            o["tutan"] += all(p["res"] == "tuttu" for p in live)
        for p in live:
            if not p["res"]:
                continue
            win = p["res"] == "tuttu"
            o["seçim"] += 1
            o["hit"] += win
            o["exp"] += p["pct"] / 100.0
            if p.get("odds"):
                o["bet"] += 1
                o["net"] += p["odds"] - 1 if win else -1
    return [{"Kupon türü": o["Kupon türü"], "Kupon": f"{o['tutan']} / {o['kupon']} tuttu", "Seçim": f"{o['hit']} / {o['seçim']} tuttu",
             "Modelin beklediği": f"{o['exp']:.1f}", "Getiri": f"%{o['net'] / o['bet'] * 100:+.0f} ({o['bet']} oranlı bahis)" if o["bet"] else "oran yok"}
            for o in out.values() if o["seçim"]]


def render_ledger():
    import json
    st.markdown("#### 🎓 Modelin karnesi")
    st.caption("Maçları her çektiğinde hazırlanan kuponlar maçtan önce otomatik kaydedilir. Oynamasan da modelin gerçekten tutup tutmadığını burada görürsün.")
    rows = ledger_load()
    c1, c2, c3 = st.columns(3, vertical_alignment="bottom")
    if c1.button("🔄 Sonuçları güncelle", use_container_width=True, disabled=not rows, key="led_settle"):
        with st.spinner("Sonuçlar aranıyor..."):
            done, wait = ledger_settle()
        st.toast(f"{done} seçim sonuçlandı, {wait} seçim bekliyor.")
    c2.download_button("⬇️ Karneyi yedekle", json.dumps(rows, ensure_ascii=False), "tahmin_karnesi.json",
                       use_container_width=True, disabled=not rows, key="led_down")
    with c3.popover("⬆️ Yedeği yükle", use_container_width=True):
        up = st.file_uploader("tahmin_karnesi.json", type=["json"], key="led_up")
        if up is not None and st.session_state.get("_led_loaded") != up.file_id:
            try:
                have = {r["id"] for r in rows}
                extra = [r for r in json.load(up) if r["id"] not in have and isinstance(r["picks"], list)]
                rows.extend(extra)
                ledger_save(rows)
                st.session_state["_led_loaded"] = up.file_id
                st.success(f"{len(extra)} kupon eklendi.")
            except (ValueError, KeyError, TypeError):
                st.error("Dosya okunamadı.")
    if not rows:
        st.info("Henüz kayıtlı tahmin yok. Maçları çekince başlar.")
        return
    report = ledger_report(rows)
    if report:
        st.dataframe(pd.DataFrame(report), hide_index=True, use_container_width=True)
        if sum(p["res"] in ("tuttu", "tutmadı") for r in rows for p in r["picks"]) < 100:
            st.caption("Henüz 100 seçimden az sonuç var; bu sayılarla karar verme, şans payı çok büyük.")
    else:
        st.caption("Sonuçlanan seçim yok. Maçlar bitince 'Sonuçları güncelle'ye bas.")
    with st.expander(f"Kayıtlı kuponlar ({len(rows)})"):
        icon = {"tuttu": "✅", "tutmadı": "❌", "iptal": "➖", None: "⏳"}
        st.dataframe(pd.DataFrame([{"Gün": r["day"], "Kupon": r["kind"], "Maç": f"{p['home']} — {p['away']}", "Bahis": p["pick"],
                                    "%": round(p["pct"], 1), "Sonuç": f"{icon.get(p['res'], '⏳')} {p['score']}"}
                                   for r in reversed(rows[-60:]) for p in r["picks"]]), hide_index=True, use_container_width=True)
    st.caption("Streamlit Cloud uygulamayı yeniden başlatınca kayıt silinebilir; ara sıra yedekle.")


def stake_advice(chance, total, bank):
    """Çeyrek Kelly; kasanın en fazla %2'si, tutma olasılığı %10'un altındaysa en fazla %0,5'i."""
    p = chance / 100.0
    if total <= 1 or p * total <= 1:
        return 0.0
    return min((p * total - 1) / (total - 1) * 0.25, 0.005 if p < 0.10 else 0.02) * bank


def af_prematch(match):
    """API-Football'dan sakat/cezalılar ve ilk 11 (düğmeyle; 2-3 istek harcar)."""
    fid = match.get("id") if match.get("_source") == "af" else None
    when = _match_datetime(match.get("utcDate"))
    if not fid and when:
        for x in af_fixtures_by_date(AF_KEY_DEFAULT, when.date().isoformat()):
            x = af_normalize_fixture(x)
            if _AF_ID_TO_CURATED.get(x.get("_af_league_id")) == match.get("_curated_key") and _same_fixture(match, x):
                fid = x["id"]
                break
    if not fid:
        return {"error": "Maç API-Football'da bulunamadı."}
    out = {}
    for name, path in (("injuries", "injuries"), ("lineups", "fixtures/lineups")):
        try:
            r = requests.get(f"{AF_BASE}/{path}", headers={"x-apisports-key": AF_KEY_DEFAULT}, params={"fixture": fid}, timeout=20)
            payload = r.json()
        except (requests.RequestException, ValueError) as exc:
            return {"error": type(exc).__name__}
        if payload.get("errors"):
            return {"error": str(payload["errors"])[:200]}
        out[name] = payload.get("response") or []
    return out


def render_prematch(d):
    """Maç öncesi durum: güç, dinlenme, puan durumu, geri dönüş, kadro."""
    import datetime as _dt
    m, info = d["match"], d.get("engine") or {}
    when = _match_datetime(m.get("utcDate"))
    st.markdown("**Maç öncesi durum**")
    lines = []
    for i, side in enumerate(("homeTeam", "awayTeam")):
        bits, name = [], m[side]["name"]
        rating = (info.get("rating") or (None, None))[i]
        if rating:
            bits.append(f"hücum {rating[0]:.2f}, savunma zaafı {rating[1]:.2f} (1.00 = lig ortalaması)")
        if (info.get("table") or (None, None))[i]:
            bits.append(info["table"][i])
        dates = list((info.get("last") or ([], []))[i])
        espn_id = (m.get("_espn_ids") or (None, None))[i]
        if espn_id:
            try:
                dates += [x["utcDate"] for x in espn_team_matches(espn_id)]
            except Exception:
                pass
        played = [x for x in map(_match_datetime, dates) if x and when and x.date() < when.date()]
        if played:
            rest = (when.date() - max(played).date()).days
            busy = len({x.date() for x in played if (when - x) <= _dt.timedelta(days=14)})
            bits.append(f"son maçtan beri {rest} gün, son 14 günde {busy} maç" + (" ⚠️ yorgun olabilir" if rest <= 3 or busy >= 4 else ""))
        lines.append(f"- **{name}:** " + (" · ".join(bits) if bits else "ek veri yok"))
    st.markdown("\n".join(lines))
    if info.get("char"):
        st.caption(f"Geri dönüş eğilimi (1.00 = ortalama): 2/1 için {info['char'][0]:.2f}, 1/2 için {info['char'][1]:.2f}")
    if info.get("gap") is not None and info["gap"] >= 12:
        st.warning(f"Form modeli piyasadan {info['gap']:.0f} puan sapıyor. Piyasa genelde daha isabetlidir; kadro veya sakatlık haberi olabilir.")
    if AF_KEY_DEFAULT:
        key = f"_pre_{m.get('id')}"
        if st.button("🏥 Sakatları ve ilk 11'i getir", key=f"btn{key}"):
            st.session_state[key] = af_prematch(m)
        pre = st.session_state.get(key)
        if pre and pre.get("error"):
            st.warning(f"Kadro bilgisi alınamadı: {pre['error']}")
        elif pre:
            out = {}
            for x in pre["injuries"]:
                out.setdefault((x.get("team") or {}).get("name", "?"), []).append(
                    f"{(x.get('player') or {}).get('name', '?')} ({(x.get('player') or {}).get('reason') or 'belirsiz'})")
            for t, names in out.items():
                st.markdown(f"**{t} eksikleri:** {', '.join(dict.fromkeys(names))}")
            for x in pre["lineups"]:
                st.markdown(f"**{(x.get('team') or {}).get('name')} ilk 11 ({x.get('formation') or '?'}):** "
                            + ", ".join((y.get("player") or {}).get("name", "?") for y in x.get("startXI") or []))
            if not out:
                st.caption("Bildirilen eksik oyuncu yok.")
            if not pre["lineups"]:
                st.caption("İlk 11 henüz açıklanmadı (genelde maçtan 20-40 dakika önce gelir).")
    st.caption("Yorgunluk, puan durumu ve kadro yalnızca bilgi içindir; yüzdelere eklenmez.")


# ══════════════════════════════════════════════════════════════════
# DERİN ANALİZ — kadro, eksikler, oyuncular, piyasa; banko seçimi bunlara dayanır
# ══════════════════════════════════════════════════════════════════
# kod: (grup, bahis sitesindeki ad, 'ft'/'ht', hangi tarafın gücüne bağlı, koşul)
BET_MARKETS = {
    "MS 1": ("Maç sonucu", "Maç Sonucu: 1", "ft", "home", lambda h, a: h > a),
    "MS 2": ("Maç sonucu", "Maç Sonucu: 2", "ft", "away", lambda h, a: a > h),
    "Çifte Şans 1X": ("Çifte şans", "Çifte Şans: 1-X", "ft", "home", lambda h, a: h >= a),
    "Çifte Şans X2": ("Çifte şans", "Çifte Şans: X-2", "ft", "away", lambda h, a: a >= h),
    "Ev 0.5 Üst": ("Takım golü", "Ev Sahibi 0,5 Alt/Üst: Üst", "ft", "home", lambda h, a: h >= 1),
    "Ev 1.5 Üst": ("Takım golü", "Ev Sahibi 1,5 Alt/Üst: Üst", "ft", "home", lambda h, a: h >= 2),
    "Ev 1.5 Alt": ("Takım golü", "Ev Sahibi 1,5 Alt/Üst: Alt", "ft", None, lambda h, a: h <= 1),
    "Dep 0.5 Üst": ("Takım golü", "Deplasman 0,5 Alt/Üst: Üst", "ft", "away", lambda h, a: a >= 1),
    "Dep 1.5 Üst": ("Takım golü", "Deplasman 1,5 Alt/Üst: Üst", "ft", "away", lambda h, a: a >= 2),
    "Dep 1.5 Alt": ("Takım golü", "Deplasman 1,5 Alt/Üst: Alt", "ft", None, lambda h, a: a <= 1),
    "1.5 Üst": ("Toplam gol", "1,5 Alt/Üst: Üst", "ft", "both", lambda h, a: h + a >= 2),
    "2.5 Üst": ("Toplam gol", "2,5 Alt/Üst: Üst", "ft", "both", lambda h, a: h + a >= 3),
    "2.5 Alt": ("Toplam gol", "2,5 Alt/Üst: Alt", "ft", None, lambda h, a: h + a <= 2),
    "3.5 Alt": ("Toplam gol", "3,5 Alt/Üst: Alt", "ft", None, lambda h, a: h + a <= 3),
    "MS KG VAR": ("Toplam gol", "Karşılıklı Gol: Var", "ft", "both", lambda h, a: h > 0 and a > 0),
    "MS KG YOK": ("Toplam gol", "Karşılıklı Gol: Yok", "ft", None, lambda h, a: h == 0 or a == 0),
    "İlk Yarı 0.5 Üst": ("İlk yarı", "İlk Yarı 0,5 Alt/Üst: Üst", "ht", "both", lambda h, a: h + a >= 1),
    "İlk Yarı 1.5 Alt": ("İlk yarı", "İlk Yarı 1,5 Alt/Üst: Alt", "ht", None, lambda h, a: h + a <= 1),
    "Ev İlk Yarı 0.5 Üst": ("İlk yarı", "İlk Yarı Ev Sahibi 0,5 Alt/Üst: Üst", "ht", "home", lambda h, a: h >= 1),
    "MS 1 ve 1.5 Üst": ("Kombine", "Maç Sonucu ve 1,5 Alt/Üst: 1 ve Üst", "ft", "home", lambda h, a: h > a and h + a >= 2),
    "MS 2 ve 1.5 Üst": ("Kombine", "Maç Sonucu ve 1,5 Alt/Üst: 2 ve Üst", "ft", "away", lambda h, a: a > h and h + a >= 2),
    "1X ve 1.5 Üst": ("Kombine", "Çifte Şans ve 1,5 Alt/Üst: 1-X ve Üst", "ft", "home", lambda h, a: h >= a and h + a >= 2),
    "X2 ve 1.5 Üst": ("Kombine", "Çifte Şans ve 1,5 Alt/Üst: X-2 ve Üst", "ft", "away", lambda h, a: a >= h and h + a >= 2),
}
BET_GROUPS = list(dict.fromkeys(v[0] for v in BET_MARKETS.values())) + ["Oyuncu"]
_MARKET_MASK = {k: np.array([[v[4](h, a) for a in range(9)] for h in range(9)], float) for k, v in BET_MARKETS.items()}


def _market_probs(hx, ax, hh, ha):
    """Gol beklentisi dizilerinden bütün bahislerin olasılığı (kod → dizi)."""
    grid = lambda x, y: _pmf(x)[:, :, None] * _pmf(y)[:, None, :]
    ft, ht = grid(hx, ax), grid(hh, ha)
    return {k: ((ft if v[2] == "ft" else ht) * _MARKET_MASK[k]).sum((1, 2)) for k, v in BET_MARKETS.items()}


_MARKET_BASE = {k: float(v[0]) for k, v in _market_probs(*(np.array([x]) for x in (1.45, 1.15, 0.64, 0.51))).items()}
_logit = lambda p: np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6)))


def _temper(p, base, fix):
    """Yüzdeyi geçmişten öğrenilen güvenle ölçekler: fix=(eğim, kayma). Eğim 1'den küçükse model fazla iddialıdır."""
    a, b = fix
    return 1 / (1 + np.exp(-(_logit(base) + b + a * (_logit(p) - _logit(base)))))


def evaluate_markets(T, P):
    """Banko bahislerini geçmişte sınar: ilk %75 ile yüzdeyi düzelt, son %25'te gerçekten tuttu mu bak."""
    _d, f1, f2, r1, r2, e1, e2, bw, _c1, _c2, _p1, _px, _ov, fh, fa, hh, ha = T.T[:17]
    w = P["w"]
    x, y = f1 * (1 - w) + r1 * w, f2 * (1 - w) + r2 * w
    ht = lambda e, v: np.clip(e * bw + v * HT_GOAL_SHARE * (1 - bw), 0.05, v * 0.65)
    probs = _market_probs(x, y, ht(e1, x), ht(e2, y))
    train = np.arange(len(T)) < len(T) * .75
    ll = lambda p, hit: -np.log(np.clip(np.where(hit, p, 1 - p), 1e-9, 1)).mean()
    shifts, hits = {}, {}
    for k, v in BET_MARKETS.items():
        a, b = (fh, fa) if v[2] == "ft" else (hh, ha)
        hits[k] = np.array([bool(v[4](i, j)) for i, j in zip(a, b)])
        z, hit = _logit(probs[k]) - _logit(_MARKET_BASE[k]), hits[k].astype(float)
        fix = np.array([1.0, 0.0])
        for _ in range(12):  # iki parametreli lojistik düzeltme (hafif çekmeli)
            q = 1 / (1 + np.exp(-(_logit(_MARKET_BASE[k]) + fix[1] + fix[0] * z[train])))
            X = np.stack([z[train], np.ones(train.sum())], 1)
            grad = X.T @ (hit[train] - q) - 5.0 * (fix - [1.0, 0.0])
            fix = fix + np.linalg.solve((X * (q * (1 - q))[:, None]).T @ X + 5.0 * np.eye(2), grad)
        fix = float(np.clip(fix[0], 0.0, 1.3)), float(np.clip(fix[1], -0.6, 0.6))
        fixed = _temper(probs[k], _MARKET_BASE[k], fix)
        if ll(fixed[~train], hits[k][~train]) < ll(probs[k][~train], hits[k][~train]):
            shifts[k], probs[k] = fix, fixed
    keys = list(BET_MARKETS)
    M = np.stack([probs[k] for k in keys], 1)[~train]
    H = np.stack([hits[k] for k in keys], 1)[~train]
    base = np.array([_MARKET_BASE[k] for k in keys])
    value = np.where((M >= .65) & (M <= .80), M * np.log(M / base), -9.0)
    pick, ok = value.argmax(1), value.max(1) > 0
    table = []
    for i, k in enumerate(keys):
        s = ok & (pick == i)
        if s.sum() >= 10:
            table.append({"Bahis": BET_MARKETS[k][1], "Seçim": int(s.sum()), "Model %": float(M[s, i].mean() * 100),
                          "Tutan %": float(H[s, i].mean() * 100)})
    rows = np.arange(len(M))
    return {"shift": shifts, "table": sorted(table, key=lambda r: -r["Seçim"]), "n": int(ok.sum()),
            "model": float(M[rows, pick][ok].mean() * 100) if ok.any() else 0.0,
            "hit": float(H[rows, pick][ok].mean() * 100) if ok.any() else 0.0}


@st.cache_data(ttl=86400, show_spinner=False, max_entries=400)
def _espn_summary_final(code, event):
    return _espn_squads(code, event)


@st.cache_data(ttl=240, show_spinner=False)
def _espn_summary_live(code, event):
    return _espn_squads(code, event)


def _espn_squads(code, event):
    r = requests.get(f"{ESPN_BASE}/{code}/summary", params={"event": event}, timeout=20)
    r.raise_for_status()
    return parse_squads(r.json())


def parse_squads(data):
    """ESPN maç özeti → takımların kadrosu, oyuncu istatistikleri ve bahis oranları."""
    teams = {}
    for t in data.get("rosters") or []:
        players = []
        for x in t.get("roster") or []:
            stat = {s.get("name"): s.get("value") for s in x.get("stats") or []}
            num = lambda k: float(stat.get(k) or 0)
            who = x.get("athlete") or {}
            players.append({"id": str(who.get("id")), "name": who.get("displayName", "?"),
                            "pos": _position_group((x.get("position") or {}).get("abbreviation")),
                            "starter": bool(x.get("starter")), "played": bool(x.get("starter") or x.get("subbedIn")),
                            "goals": num("totalGoals"), "sot": num("shotsOnTarget"), "shots": num("totalShots"),
                            "red": num("redCards")})
        teams[str((t.get("team") or {}).get("id"))] = {"formation": t.get("formation"), "players": players}

    odds = parse_espn_odds(data.get("pickcenter") or data.get("odds"))
    return {"teams": teams, "odds": odds}


def _position_group(abbr):
    a = str(abbr or "").upper().split("-")[0]
    if a in ("G", "GK"):
        return "G"
    if a in ("D", "CD", "CB", "LB", "RB", "LWB", "RWB", "WB", "SW"):
        return "D"
    return "F" if a in ("F", "CF", "LF", "RF", "ST", "LW", "RW", "S") else "M" if a else "?"


def _same_player(full, short):
    a, b = _team_tokens(full), _team_tokens(short)
    return bool(a and b) and a[-1] == b[-1] and a[0][0] == b[0][0]


def squad_report(team_id, current, past, goals, reds=(), out_names=()):
    """Takımın as oyuncuları, eksikleri ve oyuncu olasılık payları.
    current: bu maçın kadrosu (açıklanmadıysa None) · past: son maç kadroları (yeniden eskiye)
    goals: {oyuncu id: gol}, geçmiş lig maçlarından · out_names: [(ad, neden, kesin mi)]"""
    lists = [p[team_id]["players"] for p in past if sum(x["starter"] for x in p.get(team_id, {}).get("players", [])) == 11]
    now = (current or {}).get(team_id, {})
    lineup = now.get("players") or []
    confirmed = sum(x["starter"] for x in lineup) == 11
    if len(lists) < 3:
        return {"known": False, "confirmed": confirmed, "out": [], "players": [], "attack": 1.0, "defence": 1.0, "n": len(lists)}
    table = {}
    for i, players in enumerate(lists):
        for x in players:
            t = table.setdefault(x["id"], {"id": x["id"], "name": x["name"], "pos": "?", "starts": 0, "apps": 0,
                                           "sot": [], "shots": 0.0, "last": i})
            t["starts"] += x["starter"]
            if x["starter"]:
                t["pos"] = x["pos"] if t["pos"] == "?" else t["pos"]
                t["sot"].append(x["sot"])
            t["apps"] += x["played"]
            t["shots"] += x["shots"]
    team_sot = sum(sum(x["sot"] for x in p) for p in lists) or 1.0
    team_goals = sum(goals.values())
    n = len(lists)
    for t in table.values():
        sot_share = sum(t["sot"]) / team_sot
        t["goals"] = goals.get(t["id"], 0)
        t["share"] = (t["goals"] + 8 * sot_share) / (team_goals + 8)  # az veride isabetli şut payına yaslanır
    here = {x["id"]: x for x in lineup}
    out = []
    for t in table.values():
        if t["starts"] < max(3, math.ceil(n * 0.6)):
            continue
        reason, weight = None, 0.0
        listed = next(((why, sure) for nm, why, sure in out_names if _same_player(t["name"], nm)), None)
        if confirmed:
            if not here.get(t["id"], {}).get("starter"):
                reason, weight = ("yedek" if t["id"] in here else "kadroda yok"), 1.0
        elif listed:
            reason, weight = listed[0], 1.0 if listed[1] else 0.5
        elif t["id"] in reds:
            reason, weight = "son maçta kırmızı kart gördü, cezalı olabilir", 1.0
        elif t["last"] > 0:
            reason, weight = "son maçın kadrosunda yoktu", 0.5
        if reason:
            out.append({"name": t["name"], "pos": t["pos"], "why": reason, "w": weight, "share": t["share"]})
    attack = 1 - min(0.25, sum(x["share"] * x["w"] for x in out) * 0.5)
    defence = 1 + min(0.15, sum({"G": .06, "D": .04}.get(x["pos"], 0) * x["w"] for x in out))
    gone = {x["name"] for x in out if x["w"] >= 0.5}
    players = []
    for t in table.values():
        starter = here.get(t["id"], {}).get("starter") if confirmed else t["starts"] >= max(3, math.ceil(n * 0.6))
        if starter and t["name"] not in gone and t["pos"] != "G" and t["sot"]:
            players.append(t)
    return {"known": True, "confirmed": confirmed, "formation": now.get("formation"), "out": sorted(out, key=lambda x: -x["w"]),
            "players": players, "attack": attack, "defence": defence, "n": n}


def player_bets(report, team_xg):
    """Oyuncu golü ve isabetli şut olasılıkları. Küçük örneklem Gamma-Poisson ile geri çekilir."""
    prior = {"F": 0.9, "M": 0.45, "D": 0.2}
    rows = []
    for t in report["players"]:
        start = 1.0 if report["confirmed"] else min(0.95, (t["starts"] + 1) / (report["n"] + 1))
        k = 3.0
        alpha, beta = sum(t["sot"]) + prior.get(t["pos"], 0.4) * k, len(t["sot"]) + k
        rows.append({"id": t["id"], "name": t["name"], "pos": t["pos"], "starts": t["starts"], "goals": int(t["goals"]),
                     "sot_hit": sum(s >= 1 for s in t["sot"]), "sot_n": len(t["sot"]), "confirmed": report["confirmed"],
                     "p_goal": (1 - math.exp(-team_xg * t["share"])) * start * 100,
                     "p_sot": (1 - (beta / (beta + 1)) ** alpha) * start * 100})
    return sorted(rows, key=lambda r: -r["p_goal"])


def _apply_deep(d, home, away, odds):
    """Kadro ve (varsa) piyasa bilgisini gol beklentisine işler; ilk hesap d['base'] içinde saklanır."""
    keys = ("hxg", "axg", "h_htxg", "a_htxg", "stats", "top_ms", "top_ht", "score_model", "prompt")
    base = d.setdefault("base", {k: d.get(k) for k in keys})
    info, P = d.setdefault("engine", {}), st.session_state.get("_engine") or {}
    if odds and not (d.get("raw_odds") and info.get("mxg")):
        total = None
        if odds["over"] and odds["under"] and odds["line"] in (1.5, 2.5, 3.5):
            total = (1 / odds["over"]) / (1 / odds["over"] + 1 / odds["under"])
        inv = [1 / odds[k] for k in ("o1", "ox", "o2")]
        mx = market_xg(inv[0] / sum(inv), inv[1] / sum(inv), total if total else float("nan"), odds["line"] if total else 2.5)
        info["mxg"] = float(mx[0][0]), float(mx[1][0])
    info["squad"] = home["attack"] * away["defence"], away["attack"] * home["defence"]
    hx, ax = (v * k for v, k in zip(info.get("own") or (base["hxg"], base["axg"]), info["squad"]))
    if info.get("mxg"):
        keep = P.get("keep", 0.15)
        hx, ax = (v * keep + m * (1 - keep) for v, m in zip((hx, ax), info["mxg"]))
    hx2, ax2 = (float(np.clip(v, 0.2, 4.8)) for v in (hx, ax))
    model = compute_joint_score_model(hx2, ax2, base["h_htxg"] * hx2 / base["hxg"], base["a_htxg"] * ax2 / base["axg"],
                                      adjust=info.get("adjust"))
    if model:
        d.update(hxg=round(hx2, 3), axg=round(ax2, 3), h_htxg=model["ht_xg_home"], a_htxg=model["ht_xg_away"], score_model=model,
                 stats=compute_stats(model["ms_mat"], model["ht_mat"], joint_model=model),
                 top_ms=sorted(model["ms_mat"].items(), key=lambda x: -x[1]), top_ht=sorted(model["ht_mat"].items(), key=lambda x: -x[1]))


def run_deep_analysis(items, use_af=True):
    """items: mdata kayıtları. Kadro + eksik + oyuncu + oran toplar ve maçların tahminini günceller."""
    from concurrent.futures import ThreadPoolExecutor
    plans, jobs = [], {}
    for d in items:
        m, key = d["match"], d.get("curated_key")
        ids, event, code = m.get("_espn_ids"), str(m.get("_espn_event") or "").replace("espn-", ""), _ESPN_CODES.get(key)
        if not ids or not event or not code:
            d["deep"] = {"error": "Bu maç için ücretsiz kadro kaynağı yok."}
            continue
        when = _match_datetime(m.get("utcDate"))
        before = when.date().isoformat() if when else date.today().isoformat()
        rows = [x for x in league_history("espn", key) if str(x["utcDate"])[:10] < before]
        rows.sort(key=lambda x: x["utcDate"], reverse=True)
        sides = []
        for tid in map(str, ids):
            mine = [x for x in rows if tid in (x["homeTeam"]["id"], x["awayTeam"]["id"])]
            goals = {}
            for x in mine:
                for t, pid in x.get("_goals") or []:
                    if t == tid:
                        goals[pid] = goals.get(pid, 0) + 1
            recent = [x["id"].replace("espn-", "") for x in mine[:5]]
            reds = {pid for t, pid in (mine[0].get("_reds") or []) if t == tid} if mine else set()
            sides.append((tid, recent, goals, reds))
            jobs.update({(code, e, True): None for e in recent})
        jobs[(code, event, False)] = None
        plans.append((d, code, event, sides))

    def grab(job):
        try:
            return (_espn_summary_final if job[2] else _espn_summary_live)(job[0], job[1]), None
        except Exception as exc:
            return None, type(exc).__name__
    failed = 0
    bar = st.progress(0.0, text="Derin analiz: kadrolar ve oyuncular inceleniyor...") if jobs else None
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, (job, (res, error)) in enumerate(zip(list(jobs), pool.map(grab, list(jobs)))):
            jobs[job] = res
            failed += error is not None
            bar.progress((i + 1) / len(jobs), text="Derin analiz: kadrolar ve oyuncular inceleniyor...")
    if bar:
        bar.empty()
        _record_provider_diagnostic("ESPN kadro", f"{len(jobs) - failed}/{len(jobs)} maç özeti alındı")
    af_ok = use_af and bool(AF_KEY_DEFAULT) and not _af_is_suspended(AF_KEY_DEFAULT)
    for d, code, event, sides in plans:
        m, now = d["match"], jobs[(code, event, False)] or {"teams": {}, "odds": None}
        listed = {"homeTeam": [], "awayTeam": []}
        announced = all(sum(x["starter"] for x in now["teams"].get(t[0], {}).get("players", [])) == 11 for t in sides)
        af_note = None
        if af_ok and not announced:
            pre = af_prematch(m)
            if pre.get("error"):
                af_note = pre["error"]
                af_ok = not any(w in af_note.lower() for w in ("plan", "limit", "token"))
            else:
                for x in pre["injuries"]:
                    team, who = (x.get("team") or {}).get("name", ""), x.get("player") or {}
                    for s in listed:
                        if match_team_name(m[s]["name"], [team]):
                            listed[s].append((who.get("name", ""), who.get("reason") or "sakat/cezalı", who.get("type") != "Questionable"))
        reps = []
        for (tid, recent, goals, reds), s in zip(sides, listed):
            past = [jobs[(code, e, True)]["teams"] for e in recent if jobs.get((code, e, True))]
            reps.append(squad_report(tid, now["teams"], past, goals, reds, listed[s]))
        _apply_deep(d, reps[0], reps[1], now["odds"])
        deep = {"home": reps[0], "away": reps[1], "odds": now["odds"], "af": bool(listed["homeTeam"] or listed["awayTeam"]),
                "af_note": af_note, "code": code, "event": event, "at": time.time(),
                "players": [dict(p, team=m[s]["name"], side=s) for r, s, xg in zip(reps, listed, (d["hxg"], d["axg"])) for p in player_bets(r, xg)]}
        d["deep"] = deep
        if d["base"].get("prompt"):
            d["prompt"] = d["base"]["prompt"] + "\n\nDERİN ANALİZ (kadro, eksik, oyuncu; yukarıdaki sayılarla çelişirse bunları esas al):\n" + "\n".join(deep_lines(d))


def deep_lines(d):
    """Derin analizin düz metin raporu."""
    m, deep = d["match"], d.get("deep") or {}
    if deep.get("error"):
        return [deep["error"]]
    lines, base = [], d.get("base") or {}
    for key, side in (("home", "homeTeam"), ("away", "awayTeam")):
        r, name = deep[key], m[side]["name"]
        if not r["known"]:
            lines.append(f"{name}: son maç kadroları kaynakta yok, eksikler bilinmiyor.")
            continue
        head = f"{name}: ilk 11 açıklandı" + (f" ({r['formation']})" if r.get("formation") else "") if r["confirmed"] else f"{name}: ilk 11 henüz açıklanmadı, son {r['n']} maçın kadrosuna bakıldı"
        out = ", ".join(f"{x['name']} ({x['why']})" for x in r["out"][:7])
        lines.append(f"{head}. " + (f"As oyunculardan eksik veya şüpheli: {out}." if out else "As oyunculardan eksik görünmüyor."))
        if r["attack"] < 0.995 or r["defence"] > 1.005:
            lines.append(f"{name} etkisi: hücum %{(r['attack'] - 1) * 100:+.0f}, rakibin gol beklentisi %{(r['defence'] - 1) * 100:+.0f}.")
    if (d.get("engine") or {}).get("mxg") and any(v != 1 for v in d["engine"].get("squad", (1,))):
        lines.append("Bu maçta gerçek oran var; piyasa eksikleri zaten fiyatladığı için kadro etkisi olasılığa sınırlı yansır.")
    if base.get("hxg"):
        lines.append(f"Beklenen gol: {base['hxg']:.2f}-{base['axg']:.2f} → {d['hxg']:.2f}-{d['axg']:.2f} (kadro ve piyasa sonrası).")
    if deep.get("odds"):
        o = deep["odds"]
        lines.append(f"Piyasa ({o['book']}): 1 {o['o1']:.2f} · X {o['ox']:.2f} · 2 {o['o2']:.2f}.")
    top = [p for p in deep.get("players", []) if p["p_goal"] >= 15][:4]
    if top:
        lines.append("Gol adayları: " + ", ".join(f"{p['name']} %{p['p_goal']:.0f}" for p in top) + ".")
    return lines


def render_deep(d, where="detay"):
    st.markdown("**🔬 Derin analiz**")
    deep = d.get("deep")
    if st.button("🔬 Kadroları ve eksikleri incele" if not deep else "🔄 Kadroları yenile", key=f"deep_{where}_{d['match'].get('id')}",
                 help="İlk 11'ler genelde maçtan yaklaşık 1 saat önce açıklanır; o zaman yenile."):
        run_deep_analysis([d])
        st.rerun()
    if not deep:
        st.caption("Bu maç henüz derin analiz edilmedi.")
        return
    st.markdown("\n".join(f"- {x}" for x in deep_lines(d)))
    if deep.get("af_note"):
        st.caption(f"API-Football sakat listesi alınamadı: {deep['af_note'][:120]}")
    if deep.get("players"):
        st.dataframe(pd.DataFrame([{"Oyuncu": p["name"], "Takım": p["team"], "Lig golü": p["goals"],
                                    "Son maçlarda ilk 11": p["starts"], "Gol atar %": round(p["p_goal"], 1),
                                    "1+ isabetli şut %": round(p["p_sot"], 1)} for p in deep["players"][:12]]),
                     hide_index=True, use_container_width=True)
    if not deep.get("error"):
        st.caption("Eksik oyuncunun etkisi bir varsayımdır: gol payının yarısı kadar hücum kaybı (en çok %25). Geçmiş maçlarla sınanmadı.")


def _evidence(code, d):
    """Bahis iki takımın son maçlarında kaç kez tuttu? Her maç o takımın ev/deplasman yönüne çevrilir."""
    _g, _n, kind, _s, cond = BET_MARKETS[code]
    out = []
    for i, rows in enumerate(d.get("recent") or ([], [])):
        seen = [(r[0], r[1]) if kind == "ft" else (r[2], r[3]) for r in rows]
        seen = [x for x in seen if None not in x][:10]
        out.append((sum(bool(cond(*(x if i == 0 else x[::-1]))) for x in seen), len(seen)))
    return out if len(out) == 2 else [(0, 0), (0, 0)]


def match_bets(name, home, away, d, groups=None):
    """Maçın bütün bahisleri: olasılık, kanıt ve kontroller."""
    if not d.get("top_ms") or not d.get("top_ht"):
        return []
    deep = d.get("deep") or {}
    views, book = model_probs(d), market_book(d)
    known = bool(deep.get("home") and deep["home"]["known"] and deep["away"]["known"])
    out = []
    for code, (group, _label, kind, side, cond) in BET_MARKETS.items():
        if groups and group not in groups:
            continue
        p = float(views["final"].get(code, 0.0))
        ev = _evidence(code, d)
        n = ev[0][1] + ev[1][1]
        checks = {}
        if min(ev[0][1], ev[1][1]) >= 5:
            checks["form"] = (ev[0][0] + ev[1][0]) / n >= 0.6
        if known:
            loss = {"home": 1 - deep["home"]["attack"], "away": 1 - deep["away"]["attack"]}
            hurt = {"home": loss["home"], "away": loss["away"], "both": max(loss.values())}.get(side, 0.0)
            checks["kadro"] = hurt < 0.08
        if code in views["market"] and code in views["own"]:
            checks["piyasa"] = abs(views["own"][code] - views["market"][code]) <= 0.08
        odds = user_price(d, code) or (book.get(code) or (None,))[0]
        ev_pct = p * odds - 1 if odds else None
        if odds:
            checks["deger"] = ev_pct >= -0.06  # şirket payından daha kötü fiyat istemeyiz
        why = [f"{home} maçlarında: son {ev[0][1]} maçın {ev[0][0]} tanesinde tuttu", f"{away} maçlarında: son {ev[1][1]} maçın {ev[1][0]} tanesinde tuttu"] if n else []
        out.append({"match": name, "pick": code, "group": group, "pct": p * 100, "odds": odds, "value": ev_pct, "checks": checks, "why": why,
                    "edge": p * math.log(max(p, 1e-6) / _MARKET_BASE[code]),
                    "strong": p >= 0.70 and checks.get("form") is True and checks.get("kadro") is True and checks.get("piyasa") is not False and checks.get("deger") is not False
                              and not d.get("form_partial")})
    if not groups or "Oyuncu" in groups:
        out += player_picks(name, d)
    return out


def player_picks(name, d, kinds=("sot", "goal")):
    deep, out = d.get("deep") or {}, []
    for p in deep.get("players") or []:
        why = [f"{p['team']} · ligde {p['goals']} gol", f"ilk 11 başladığı son {p['sot_n']} maçın {p['sot_hit']} tanesinde isabetli şut",
               "ilk 11'de ✅" if p["confirmed"] else "ilk 11 henüz açıklanmadı"]
        for kind, text, pct in (("sot", "1+ isabetli şut", p["p_sot"]), ("goal", "gol atar", p["p_goal"])):
            if kind in kinds:
                out.append({"match": name, "pick": f"{p['name']} {text}", "group": "Oyuncu", "pct": pct, "odds": None, "why": why,
                            "checks": {"kadro": p["confirmed"]} if p["confirmed"] else {}, "edge": pct / 100 * 0.15,
                            "strong": p["confirmed"] and pct >= 70 and p["sot_n"] >= 4, "player": {"id": p["id"], "kind": kind},
                            "event": [deep["code"], deep["event"]]})
    return out


def _bet_score(p):
    """Maç içinde seçim: başarısız kontrol en ağır, sonra o maça özgü üstünlük."""
    return -sum(v is False for v in p["checks"].values()), p["strong"], p["edge"]


def build_banko_coupon(pool, size, allow_fill=True, groups=None, min_odds=1.25, max_same=2):
    """Her maçtan en iyi banko. Çok düşük oranlı (neredeyse kesin) bahisler elenir; aynı bahis en çok max_same kez girer."""
    groups = groups or [g for g in BET_GROUPS if g != "Oyuncu"]
    best = []
    for item in pool:
        options = [p for p in match_bets(*item, groups) if 65.0 <= p["pct"] <= 100.0 / min_odds
                   and p["edge"] > 0 and not (p["odds"] and p["odds"] < min_odds)]
        if not allow_fill:
            options = [p for p in options if p["strong"]]
        best.append(sorted(options, key=_bet_score, reverse=True)[:6])
    best = sorted((b for b in best if b), key=lambda b: (b[0]["strong"], _bet_score(b[0])[0], b[0]["pct"]), reverse=True)
    picks, count = [], {}
    for options in best:
        p = next((x for x in options if count.get(x["group"] if x["group"] == "Oyuncu" else x["pick"], 0) < max_same), None)
        if p:
            k = p["group"] if p["group"] == "Oyuncu" else p["pick"]
            count[k] = count.get(k, 0) + 1
            picks.append(p)
        if len(picks) >= size:
            break
    return picks


def build_player_coupon(pool, size, kind="goal"):
    """Her maçtan olasılığı en yüksek oyuncu bahsi."""
    best = []
    for name, _h, _a, d in pool:
        rows = player_picks(name, d, (kind,))
        if rows:
            best.append(max(rows, key=lambda p: p["pct"]))
    return sorted(best, key=lambda p: -p["pct"])[:size]


def deep_targets(pool, limit):
    """Derin analize girecek maçlar: kadro kaynağı olan ve banko adayı en güçlü maçlar."""
    def rank(item):
        rows = [p for p in match_bets(*item) if 65.0 <= p["pct"] <= 80.0]
        return max((_bet_score(p) for p in rows), default=(-9, False, 0.0))
    able = [i for i in pool if i[3]["match"].get("_espn_event")]
    return [i[3] for i in sorted(able, key=rank, reverse=True)[:limit]]


def settle_player(p):
    """Oyuncu bahsi: True/False; oyuncu oynamadıysa 'iptal'; bilinmiyorsa None."""
    try:
        squads = _espn_squads(*p["event"])["teams"]
    except Exception:
        return None
    who = [x for t in squads.values() for x in t["players"] if x["id"] == p["player"]["id"]]
    if not squads or not any(t["players"] for t in squads.values()):
        return None
    if not who or not who[0]["played"]:
        return "iptal"
    return who[0]["goals" if p["player"]["kind"] == "goal" else "sot"] >= 1


# ══════════════════════════════════════════════════════════════════
# DEĞER MOTORU — gerçek oran × güvenilir olasılık
# Güvenilir olasılık = marjdan arındırılmış piyasa + modelin sınavda hak ettiği ağırlık.
# ══════════════════════════════════════════════════════════════════
EXTRA_MARKETS = {
    "MS X": ("Maç sonucu", "Maç Sonucu: X", "ft", None, lambda h, a: h == a),
    "Çifte Şans 12": ("Çifte şans", "Çifte Şans: 1-2", "ft", None, lambda h, a: h != a),
    "1.5 Alt": ("Toplam gol", "1,5 Alt/Üst: Alt", "ft", None, lambda h, a: h + a <= 1),
    "3.5 Üst": ("Toplam gol", "3,5 Alt/Üst: Üst", "ft", "both", lambda h, a: h + a >= 4),
    "6+ Gol": ("Toplam gol", "Toplam Gol: 6+", "ft", "both", lambda h, a: h + a >= 6),
    "Ev 0.5 Alt": ("Takım golü", "Ev Sahibi 0,5 Alt/Üst: Alt", "ft", None, lambda h, a: h == 0),
    "Dep 0.5 Alt": ("Takım golü", "Deplasman 0,5 Alt/Üst: Alt", "ft", None, lambda h, a: a == 0),
    "İlk Yarı 1": ("İlk yarı", "İlk Yarı Sonucu: 1", "ht", "home", lambda h, a: h > a),
    "İlk Yarı X": ("İlk yarı", "İlk Yarı Sonucu: X", "ht", None, lambda h, a: h == a),
    "İlk Yarı 2": ("İlk yarı", "İlk Yarı Sonucu: 2", "ht", "away", lambda h, a: a > h),
    "İlk Yarı 1.5 Üst": ("İlk yarı", "İlk Yarı 1,5 Alt/Üst: Üst", "ht", "both", lambda h, a: h + a >= 2),
    "İlk Yarı 0.5 Alt": ("İlk yarı", "İlk Yarı 0,5 Alt/Üst: Alt", "ht", None, lambda h, a: h + a == 0),
}
ALL_MARKETS = {**BET_MARKETS, **EXTRA_MARKETS}
VALUE_CLASSES = ("🟢 Güçlü Value", "🟡 Orta Value", "⚪ Düşük Value", "➖ Value Yok", "❔ Veri Yetersiz")


def american_to_decimal(v):
    s = str(v if v is not None else "").strip().upper().replace("−", "-")
    if s in ("EVEN", "EV"):
        return 2.0
    try:
        x = float(s)
    except ValueError:
        return None
    return None if not math.isfinite(x) or abs(x) < 100 else round(1 + (x / 100 if x > 0 else 100 / -x), 3)


def parse_espn_odds(items):
    """ESPN'deki bahis şirketi oranı; açılış oranı varsa o da alınır. Eksikse None (uydurulmaz)."""
    for o in items or []:
        if not isinstance(o, dict):
            continue

        def quote(when):
            line = o.get("moneyline") or {}
            tot = o.get("total") or {}
            pick = lambda box, side: american_to_decimal((((box.get(side) or {}).get(when)) or {}).get("odds"))
            old = when == "close"
            three = [pick(line, s) or (american_to_decimal((o.get(k) or {}).get("moneyLine")) if old else None)
                     for s, k in (("home", "homeTeamOdds"), ("draw", "drawOdds"), ("away", "awayTeamOdds"))]
            text = str((((tot.get("over") or {}).get(when)) or {}).get("line") or "")
            number = re.search(r"\d+(?:\.\d+)?", text)
            return {"o1": three[0], "ox": three[1], "o2": three[2],
                    "line": float(number.group()) if number else (o.get("overUnder") if old else None),
                    "over": pick(tot, "over") or (american_to_decimal(o.get("overOdds")) if old else None),
                    "under": pick(tot, "under") or (american_to_decimal(o.get("underOdds")) if old else None)}
        now, first = quote("close"), quote("open")
        if all(now[k] for k in ("o1", "ox", "o2")):
            now["book"] = (o.get("provider") or {}).get("name", "ESPN")
            now["open"] = first if all(first[k] for k in ("o1", "ox", "o2")) else None
            return now
    return None


def odds_from_espn(o):
    """ESPN oranını uygulamanın ortak oran biçimine çevirir."""
    if not o:
        return None
    half = o.get("line") == 2.5
    return {"o1": o["o1"], "ox": o["ox"], "o2": o["o2"], "o25_ov": o["over"] if half else None, "o25_un": o["under"] if half else None,
            "line": o.get("line"), "over": o.get("over"), "under": o.get("under"), "open": o.get("open"),
            "source": f"{o.get('book', 'ESPN')} (ESPN)"}


def _prob_table(top_ms, top_ht):
    """Skor dağılımlarından bütün bahislerin 0-1 arası olasılığı."""
    out = {}
    for k, v in ALL_MARKETS.items():
        cells = top_ms if v[2] == "ft" else top_ht
        out[k] = min(1.0, max(0.0, sum(p for (h, a), p in cells if v[4](h, a)) / 100.0))
    return out


def model_probs(d):
    """Üç ayrı görüş: 'own' (takım gücü modeli), 'market' (marjsız piyasa), 'final' (güvenilir karışım)."""
    sig = (d.get("hxg"), d.get("axg"), str(d.get("raw_odds")), bool(d.get("deep")))
    if d.get("_probs") and d["_probs"][0] == sig:
        return d["_probs"][1]
    info, P = d.get("engine") or {}, st.session_state.get("_engine") or {}
    shift = (P.get("markets") or {}).get("shift", {})
    keep = (P.get("value") or {}).get("keep", 0.15)  # sınav yapılamadıysa temkinli varsayım
    temper = lambda t: {k: float(_temper(p, _MARKET_BASE[k], shift[k])) if k in shift else p for k, p in t.items()}
    own, own_model = {}, None
    if info.get("own") and not d.get("form_partial"):
        mult = info.get("squad", (1.0, 1.0))
        x, y = (float(np.clip(v * m, 0.2, 4.8)) for v, m in zip(info["own"], mult))
        own_model = compute_joint_score_model(x, y, x * HT_GOAL_SHARE, y * HT_GOAL_SHARE, adjust=info.get("adjust"))
        if own_model:
            own = temper(_prob_table(own_model["ms_mat"].items(), own_model["ht_mat"].items()))
    market, quoted = {}, {}
    if info.get("mxg"):
        mx = info["mxg"]
        m = compute_joint_score_model(*mx, mx[0] * HT_GOAL_SHARE, mx[1] * HT_GOAL_SHARE)
        if m:
            market = _prob_table(m["ms_mat"].items(), m["ht_mat"].items())
    for label, (_price, _book, p) in market_book(d).items():
        if p is not None:
            market[label] = quoted[label] = p
    base = temper(_prob_table(d.get("top_ms") or [], d.get("top_ht") or [])) if d.get("top_ms") else {}
    special = {}
    for src, table in ((own_model, own), (d.get("score_model"), special)):
        if src:
            table.update({f"İY/MS {k}": v / 100.0 for k, v in src["combos"].items()})
            table.update({f"MS {h}-{a}": v / 100.0 for (h, a), v in src["ms_mat"].items()})
            table.update({f"İY {h}-{a}": v / 100.0 for (h, a), v in src["ht_mat"].items()})
            table["İY KG VAR / MS KG VAR"] = (src.get("kg_combo") or {}).get("VV", 0) / 100.0
    final = dict(special, **base)
    for k, q in market.items():
        final[k] = keep * own[k] + (1 - keep) * q if k in own else q
    out = {"own": own, "market": market, "final": final, "quoted": quoted}
    d["_probs"] = sig, out
    return out


def market_book(d):
    """Gerçek oranlar: bahis → (oran, şirket, marjdan arındırılmış olasılık). Oran yoksa bahis listede olmaz."""
    out = {}

    def group(keys, prices, book, pct=None):
        good = [p if p and p > 1 else None for p in prices]
        total = sum(1 / p for p in good) if all(good) else None
        for i, (k, p) in enumerate(zip(keys, good)):
            if p:
                out.setdefault(k, (float(p), book, pct[i] if pct and pct[i] else (1 / p / total if total else None)))
    raw, oa = d.get("raw_odds") or {}, d.get("odds_analysis") or {}
    if not raw and oa.get("_source") == "manuel":
        raw = {"o1": oa["o1"], "ox": oa["ox"], "o2": oa["o2"], "source": "manuel"}
    if raw and odds_provenance(raw.get("source", "")).get("is_real"):
        src, c = str(raw.get("source", ""))[:28], raw.get("consensus_probs") or {}
        pct = [float(c[k]) / 100 if c.get(k) else None for k in ("p1", "px", "p2")]
        group(("MS 1", "MS X", "MS 2"), [_safe_float(raw.get(k)) for k in ("o1", "ox", "o2")], src, pct if all(pct) else None)
        group(("2.5 Üst", "2.5 Alt"), [_safe_float(raw.get(k)) for k in ("o25_ov", "o25_un")], src)
        if raw.get("line") in (1.5, 3.5):
            group((f"{raw['line']} Üst", f"{raw['line']} Alt"), [raw.get("over"), raw.get("under")], src)
    eo = (d.get("deep") or {}).get("odds")
    if eo:
        group(("MS 1", "MS X", "MS 2"), [eo["o1"], eo["ox"], eo["o2"]], eo.get("book", "ESPN"))
        if eo.get("line") in (1.5, 2.5, 3.5):
            group((f"{eo['line']} Üst", f"{eo['line']} Alt"), [eo.get("over"), eo.get("under")], eo.get("book", "ESPN"))

    def summary(box, names):
        for raw_key, price in ((box or {}).get("best_odds") or {}).items():
            label = names(raw_key)
            pct = ((box.get("consensus_pct") or {}).get(raw_key))
            if label and price and price > 1:
                out.setdefault(label, (float(price), (box.get("best_book") or {}).get(raw_key, "?"), pct / 100 if pct else None))
    b = d.get("btts_odds") or {}
    summary(b.get("ms"), {"yes": "MS KG VAR", "no": "MS KG YOK"}.get)
    summary(b.get("combo"), {"yes/yes": "İY KG VAR / MS KG VAR"}.get)
    sp = (d.get("special_odds") or {}).get("markets") or {}
    plain = lambda prefix: lambda k: None if k.startswith("__") else f"{prefix} {k}"
    summary(sp.get("halftime_fulltime"), plain("İY/MS"))
    summary(sp.get("correct_score"), plain("MS"))
    summary(sp.get("correct_score_h1"), plain("İY"))
    return out


def classify_value(ev, enough):
    if not enough or ev is None:
        return VALUE_CLASSES[4]
    return VALUE_CLASSES[0 if ev >= 0.05 else 1 if ev >= 0.02 else 2 if ev > 0 else 3]


def risk_level(p):
    return "Düşük" if p >= 0.6 else "Orta" if p >= 0.4 else "Yüksek" if p >= 0.15 else "Çok yüksek"


def match_name(d):
    return f"{d['match']['homeTeam']['name']} — {d['match']['awayTeam']['name']}"


def user_price(d, label):
    return (st.session_state.get("user_odds") or {}).get(f"{match_name(d)}|{label}")


def value_rows(d):
    """Maçın fiyatı bilinen her bahsi için olasılık, adil oran, EV, risk, güven ve sınıf."""
    if d.get("form_missing") or not d.get("top_ms"):
        return []
    probs, book, out = model_probs(d), market_book(d), []
    prefix = match_name(d) + "|"
    mine = {k[len(prefix):]: v for k, v in (st.session_state.get("user_odds") or {}).items() if k.startswith(prefix)}
    deep = d.get("deep") or {}
    squad = bool(deep.get("home") and deep["home"]["known"] and deep["away"]["known"])
    for label in dict.fromkeys([*book, *mine]):
        price, source = (mine[label], "iddaa (senin girdiğin)") if label in mine else book[label][:2]
        own, market, p = probs["own"].get(label), probs["market"].get(label), probs["final"].get(label)
        if p is None or not price or price <= 1:
            continue
        ev = p * price - 1
        enough = market is not None and not d.get("form_partial") and ev <= 0.25  # daha büyüğü hemen her zaman hatalı/eski orandır
        notes = []
        if market is None:
            notes.append("karşılaştıracak piyasa oranı yok")
        elif label not in probs["quoted"]:
            notes.append("piyasa olasılığı maç oranlarından türetildi")
        if d.get("form_partial"):
            notes.append("takım verisi eksik")
        if own is not None and own * price - 1 >= 0.05 and ev <= 0:
            notes.append("model avantaj görüyor, piyasa onaylamıyor")
        if ev > 0.15:
            notes.append("avantaj gerçek olamayacak kadar büyük; oranı kontrol et")
        trust = 0 if not enough or ev > 0.15 else 1 + (label in probs["quoted"]) + squad
        out.append({"mid": d["match"]["id"], "Maç": match_name(d), "Lig": d.get("league_name", ""), "Saat": _when_text(d["match"]), "label": label,
                    "Bahis": _iddaa_market(label), "own": own, "market": market, "p": p, "odds": float(price), "book": source,
                    "fair": 1 / max(p, 1e-6), "ev": ev, "model_ev": own * price - 1 if own is not None else None,
                    "risk": risk_level(p), "conf": ("Düşük", "Orta", "Yüksek", "Yüksek")[trust], "trust": trust,
                    "cls": classify_value(ev, enough), "note": "; ".join(notes)})
    return sorted(out, key=lambda r: (VALUE_CLASSES.index(r["cls"]), -r["ev"]))


def evaluate_value(T, P):
    """Değer sınavı: modelin görmediği son %25 maçta, gerçek oranlarla 1'er birim oynansaydı ne olurdu?"""
    N = len(T)
    f1, f2, r1, r2, fh, fa = (T[:, i] for i in (1, 2, 3, 4, 13, 14))
    o, best = T[:, 18:23], T[:, 23:28]
    w = P["w"]
    x, y = f1 * (1 - w) + r1 * w, f2 * (1 - w) + r2 * w
    grid = _pmf(x)[:, :, None] * _pmf(y)[:, None, :]
    diff = _diff(grid)
    over = (grid * _MARKET_MASK["2.5 Üst"]).sum((1, 2))
    own = np.stack([diff[:, 9:].sum(1), diff[:, 8], diff[:, :8].sum(1), over, 1 - over], 1)
    inv = 1 / o
    mkt = np.concatenate([inv[:, :3] / inv[:, :3].sum(1, keepdims=True), inv[:, 3:] / inv[:, 3:].sum(1, keepdims=True)], 1)
    win = np.stack([fh > fa, fh == fa, fh < fa, fh + fa > 2, fh + fa < 3], 1)
    idx = np.arange(N)
    B, C = (idx >= N * .5) & (idx < N * .75), idx >= N * .75
    ok = ~np.isnan(mkt).any(1)
    if (ok & C).sum() < 300:
        return {"keep": 0.15, "rows": [], "model": [], "n": 0}
    loss = lambda k, m: -np.log(np.clip(k * own + (1 - k) * mkt, 1e-9, 1))[:, :3][win[:, :3] & m[:, None]].mean()
    keep = min((0.0, .05, .1, .15, .25, .35, .5, .75, 1.0), key=lambda k: loss(k, ok & B))

    def table(p, price, names):
        ev, out = p * price - 1, []
        for name, lo, hi in names:
            s = (ev >= lo) & (ev < hi) & (ok & C)[:, None] & (price > 1)
            n = int(s.sum())
            if n >= 30:
                gain = np.where(win, price - 1, -1.0)[s]
                out.append({"Sınıf": name, "Bahis": n, "Beklenen %": float(ev[s].mean() * 100), "Gerçek getiri %": float(gain.mean() * 100),
                            "± hata": float(gain.std() / n ** .5 * 100)})
        return out
    classes = [(VALUE_CLASSES[0], .05, 9), (VALUE_CLASSES[1], .02, .05), (VALUE_CLASSES[2], 0, .02), (VALUE_CLASSES[3], -9, 0)]
    price = np.where(np.isnan(best), o, best)
    return {"keep": float(keep), "n": int((ok & C).sum()), "rows": table(keep * own + (1 - keep) * mkt, price, classes),
            "model": table(own, o, [("EV %20+", .2, 9), ("EV %10-20", .1, .2), ("EV %5-10", .05, .1), ("EV %0-5", 0, .05)]),
            "loss_own": float(loss(1.0, ok & C)), "loss_market": float(loss(0.0, ok & C)), "loss_mix": float(loss(keep, ok & C))}


def fit_elo(rows, start=None):
    """Takım Elo puanları; rows: (gün, ev, deplasman, ev golü, deplasman golü), tarih sıralı."""
    elo = dict(start or {})
    for _d, h, a, gh, ga in (r[:5] for r in rows):
        x = elo.get(h, 1500.0) - elo.get(a, 1500.0)
        step = 18 * math.log(abs(gh - ga) + 1.7) * ((1.0 if gh > ga else 0.5 if gh == ga else 0.0) - 1 / (1 + 10 ** (-(x + 65) / 400)))
        elo[h], elo[a] = elo.get(h, 1500.0) + step, elo.get(a, 1500.0) - step
    return elo


def elo_probs(diff, coef):
    """Elo farkından 1/X/2 olasılığı (çok sınıflı lojistik; X temel sınıf)."""
    z = np.atleast_1d(diff) / 100.0
    a, b = np.exp(np.clip(coef[0] + coef[1] * z, -20, 20)), np.exp(np.clip(coef[2] + coef[3] * z, -20, 20))
    return np.stack([a, np.ones_like(a), b], 1) / (1 + a + b)[:, None]


def elo_blend(x, y, diff, E):
    """Güç modelinin 1X2 görüşünü Elo ile harmanlar, toplam gol görüşünü korur."""
    grid = _pmf(x)[:, :, None] * _pmf(y)[:, None, :]
    q = _diff(grid)
    own = np.stack([q[:, 9:].sum(1), q[:, 8], q[:, :8].sum(1)], 1)
    p = (1 - E["w"]) * own + E["w"] * elo_probs(diff, E["coef"])
    return market_xg(p[:, 0], p[:, 1], (grid * _MARKET_MASK["2.5 Üst"]).sum((1, 2)))


def train_elo(T):
    """Elo katkısını sınar; son %25'te iyileştirmezse None."""
    N = len(T)
    r1, r2, z = T[:, 3], T[:, 4], T[:, 17]
    y = np.where(T[:, 13] > T[:, 14], 0, np.where(T[:, 13] == T[:, 14], 1, 2))
    idx = np.arange(N)
    A, B, C = idx < N * .5, (idx >= N * .5) & (idx < N * .75), idx >= N * .75
    coef, X = np.array([0.5, 0.5, 0.0, -0.5]), np.stack([np.ones(N), z / 100.0], 1)
    for _ in range(25):  # Newton
        p = elo_probs(z, coef)[A]
        g = np.concatenate([X[A].T @ ((y[A] == 0) - p[:, 0]), X[A].T @ ((y[A] == 2) - p[:, 2])])
        block = lambda v: (X[A] * v[:, None]).T @ X[A]
        H = np.block([[block(p[:, 0] * (1 - p[:, 0])), -block(p[:, 0] * p[:, 2])], [-block(p[:, 0] * p[:, 2]), block(p[:, 2] * (1 - p[:, 2]))]])
        coef = coef + np.linalg.solve(H + np.eye(4), g)
    q = _diff(_pmf(r1)[:, :, None] * _pmf(r2)[:, None, :])
    own = np.stack([q[:, 9:].sum(1), q[:, 8], q[:, :8].sum(1)], 1)
    e = elo_probs(z, coef)
    loss = lambda w, m: -np.log(np.clip(((1 - w) * own + w * e)[idx, y], 1e-9, 1))[m].mean()
    w = min((0.0, .25, .5, .75), key=lambda v: loss(v, B))
    if w == 0 or loss(w, C) >= loss(0.0, C):
        return None
    return {"w": w, "coef": [float(c) for c in coef], "before": float(loss(0.0, C)), "after": float(loss(w, C))}


# ── Kalıcı kayıt: tahminler, bahisler, kasa, oran geçmişi ──
_STORE_FILE = os.environ.get("VERI_DOSYASI", "betanalyst_veri.json")
_STORE_EMPTY = {"preds": {}, "bets": [], "bank": {}, "odds": {}, "prefs": {}}


def store():
    import json
    if "store" not in st.session_state:
        try:
            with open(_STORE_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        st.session_state["store"] = {k: data.get(k, type(v)()) for k, v in _STORE_EMPTY.items()}
    return st.session_state["store"]


def store_save():
    import json
    try:
        with open(_STORE_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(store(), f, ensure_ascii=False)
        os.replace(_STORE_FILE + ".tmp", _STORE_FILE)
    except OSError:
        st.session_state["_store_error"] = True


def _now_iso():
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


_RECORD_MARKETS = ("MS 1", "MS X", "MS 2", "1.5 Üst", "2.5 Üst", "3.5 Üst", "6+ Gol", "MS KG VAR", "Ev 1.5 Üst", "Dep 1.5 Üst",
                   "İlk Yarı 1", "İlk Yarı X", "İlk Yarı 2", "İlk Yarı 0.5 Üst", "İlk Yarı 1.5 Üst")


def record_predictions(mdata):
    """Her maçın tahminini tarih-saatle bir kez yazar. Yazılmış tahmin sonradan DEĞİŞTİRİLMEZ;
    kadro incelemesinden sonraki tahmin ayrı bir kayıt ('kadro') olur."""
    preds, odds, now = store()["preds"], store()["odds"], _now_iso()
    for d in mdata.values():
        m = d["match"]
        if d.get("form_missing") or not d.get("top_ms") or not _coupon_is_upcoming(m):
            continue
        confirmed = bool((d.get("deep") or {}).get("home") and d["deep"]["home"]["confirmed"] and d["deep"]["away"]["confirmed"])
        name = f"{d.get('curated_key')}|{str(m.get('utcDate'))[:10]}|{match_name(d)}"
        book = market_book(d)
        if all(k in book for k in ("MS 1", "MS X", "MS 2")):
            snap = [book[k][0] for k in ("MS 1", "MS X", "MS 2", "2.5 Üst", "2.5 Alt") if k in book]
            hist = odds.setdefault(name, [])
            if not hist or hist[-1][1:] != snap:
                hist.append([now, *snap])
        pid = f"{name}|{'kadro' if confirmed else 'ilk'}"
        if pid in preds:
            continue
        probs, values = model_probs(d), {r["label"]: r for r in value_rows(d)}
        keep = lambda t: {k: round(t[k], 4) for k in _RECORD_MARKETS if k in t}
        preds[pid] = {"made": now, "utc": m.get("utcDate", ""), "stage": "kadro" if confirmed else "ilk", "key": d.get("curated_key"),
                      "league": d.get("league_name", ""), "home": m["homeTeam"]["name"], "away": m["awayTeam"]["name"],
                      "event": [_ESPN_CODES.get(d.get("curated_key")), str(m.get("_espn_event") or "").replace("espn-", "")],
                      "weak": bool(d.get("form_partial")), "p": {k: keep(probs[k]) for k in ("own", "market", "final")},
                      "odds": {k: [r["odds"], round(r["ev"], 4), r["cls"]] for k, r in values.items()}, "res": None}
    limit = (date.today().toordinal() - 20)
    for k in [k for k in odds if date.fromisoformat(k.split("|")[1]).toordinal() < limit]:
        odds.pop(k)
    store_save()


def _result_finder():
    """(maç, lig anahtarı) → biten/iptal edilen kaynak kaydı. Aynı gün ve lig bir kez sorgulanır."""
    cache = {}

    def results(day, key):
        if (day, key) not in cache:
            found = list(espn_day(day, [key])) if key in _ESPN_CODES else []
            if key == "de_3liga":
                found += openliga_day(day)
            if AF_KEY_DEFAULT and not _af_is_suspended(AF_KEY_DEFAULT):
                if (day, None) not in cache:
                    cache[(day, None)] = [af_normalize_fixture(x) for x in af_fixtures_by_date(AF_KEY_DEFAULT, day)]
                found += [x for x in cache[(day, None)] if _AF_ID_TO_CURATED.get(x.get("_af_league_id")) == key]
            if key in _CSV_HT or key in _CSV_FT:
                found += [x for x in league_history("csv", key) if str(x["utcDate"])[:10] == day]
            cache[(day, key)] = found
        return cache[(day, key)]

    def find(home, away, utc, key):
        when = _match_datetime(utc)
        probe = {"utcDate": utc, "homeTeam": {"name": home}, "awayTeam": {"name": away}}
        return [x for x in results(when.date().isoformat(), key) if _same_fixture(probe, x)] if when else []
    return find


def _age_seconds(utc):
    import datetime as _dt
    when = _match_datetime(utc)
    return (_dt.datetime.now(_dt.timezone.utc) - when).total_seconds() if when else 0


def settle_store():
    """Biten maçların tahmin ve bahislerini sonuçlandırır. Olasılıklara dokunmaz."""
    find, data, done = _result_finder(), store(), 0
    closing = {}
    for pid, p in data["preds"].items():
        if p["res"] or _age_seconds(p["utc"]) < 6900:
            continue
        for m in find(p["home"], p["away"], p["utc"], p["key"]):
            ft, ht = m["score"]["fullTime"], m["score"].get("halfTime") or {}
            if m["status"] in ("POSTPONED", "CANCELLED"):
                p["res"] = {"void": True}
            elif m["status"] == "FINISHED" and ft.get("home") is not None:
                if p["res"] and p["res"].get("ht"):
                    continue
                p["res"] = {"ft": [ft["home"], ft["away"]], "ht": [ht["home"], ht["away"]] if ht.get("home") is not None else None}
        if not p["res"] and _age_seconds(p["utc"]) > 7 * 86400:
            p["res"] = {"void": True}
        if p["res"] and not p["res"].get("void"):
            done += 1
            code, event = (p.get("event") or [None, None])[:2]
            if p.get("odds") and code and event:  # kapanış oranı
                if (code, event) not in closing and len(closing) < 80:
                    try:
                        o = _espn_summary_final(code, event)["odds"]
                    except Exception:
                        o = None
                    closing[code, event] = o
                o = closing.get((code, event))
                if o:
                    p["close"] = {"MS 1": o["o1"], "MS X": o["ox"], "MS 2": o["o2"]}
                    if o.get("line") in (1.5, 2.5, 3.5) and o.get("over") and o.get("under"):
                        p["close"].update({f"{o['line']} Üst": o["over"], f"{o['line']} Alt": o["under"]})
    for b in data["bets"]:
        if b["res"] != "Bekliyor" or not b.get("picks"):
            continue
        for p in b["picks"]:
            if p.get("res") or _age_seconds(p["utc"]) < 6900:
                continue
            for m in find(p["home"], p["away"], p["utc"], p["key"]):
                ft, ht = m["score"]["fullTime"], m["score"].get("halfTime") or {}
                if m["status"] in ("POSTPONED", "CANCELLED"):
                    p["res"] = "iptal"
                elif m["status"] == "FINISHED":
                    hit = settle_player(p) if p.get("player") else settle_pick(p["pick"], ft["home"], ft["away"], ht.get("home"), ht.get("away"))
                    if hit is not None:
                        p["res"] = hit if hit == "iptal" else "tuttu" if hit else "tutmadı"
                if p.get("res"):
                    break
        states = [p.get("res") for p in b["picks"]]
        if "tutmadı" in states:
            b["res"] = "Kaybetti"
        elif all(states):
            if all(s == "iptal" for s in states):
                b["res"] = "İptal"
            else:
                b["res"] = "Kazandı"
                for p in b["picks"]:
                    if p["res"] == "iptal" and p.get("odds"):  # iptal edilen maçın oranı 1 sayılır
                        b["odds"] = round(b["odds"] / p["odds"], 3)
        done += b["res"] != "Bekliyor"
    store_save()
    return done


# ── Ölçüm ──
def _hit(label, res):
    ht = res.get("ht") or [None, None]
    return settle_pick(label, *res["ft"], *ht)


def prediction_events(preds, source="final"):
    """Sonuçlanmış her (tahmin, bahis) çifti: olasılık, tuttu mu, oran, EV, kapanış."""
    out = []
    for p in preds.values():
        if not p.get("res") or p["res"].get("void"):
            continue
        for label, q in p["p"].get(source, {}).items():
            hit = _hit(label, p["res"])
            if hit is None:
                continue
            quote = (p.get("odds") or {}).get(label) or [None, None, None]
            out.append({"label": label, "group": (ALL_MARKETS.get(label) or ("Diğer",))[0], "league": p["league"], "stage": p["stage"],
                        "p": min(1 - 1e-6, max(1e-6, q)), "hit": bool(hit), "odds": quote[0], "ev": quote[1], "utc": p["utc"],
                        "close": (p.get("close") or {}).get(label)})
    return out


def measure(events):
    """Brier, log loss, kalibrasyon ve (oran varsa) düz bahis getirisi ile CLV."""
    if not events:
        return None
    p, y = np.array([e["p"] for e in events]), np.array([e["hit"] for e in events], float)
    bets = [e for e in events if e["odds"] and (e["ev"] or 0) > 0]
    clv = [e["odds"] / e["close"] - 1 for e in bets if e["close"]]
    return {"n": len(events), "expected": float(p.mean() * 100), "actual": float(y.mean() * 100), "gap": float((y.mean() - p.mean()) * 100),
            "brier": float(((p - y) ** 2).mean()), "logloss": float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean()), "bets": len(bets),
            "roi": float(np.mean([e["odds"] - 1 if e["hit"] else -1 for e in bets]) * 100) if bets else None,
            "clv": float(np.mean(clv) * 100) if clv else None}


def calibration_table(events, width=0.1):
    bins = {}
    for e in events:
        bins.setdefault(min(int(e["p"] / width), int(1 / width) - 1), []).append(e)
    return [{"Tahmin %": round(np.mean([e["p"] for e in v]) * 100, 1), "Gerçekleşen %": round(np.mean([e["hit"] for e in v]) * 100, 1),
             "Sayı": len(v)} for _k, v in sorted(bins.items()) if len(v) >= 10]


# ── Kasa ──
_BANK_DEFAULT = {"budget": 1000.0, "daily": 50.0, "day_loss": 50.0, "week_loss": 150.0, "mode": "Sabit %1", "chase": True}


def bank_settings():
    bank = store()["bank"]
    for k, v in _BANK_DEFAULT.items():
        bank.setdefault(k, v)
    return bank


def bet_net(b):
    if b["res"] == "Kazandı":
        return b["stake"] * (b["odds"] - 1)
    return -b["stake"] if b["res"] == "Kaybetti" else 0.0


def bank_stats(bets, budget):
    done = [b for b in bets if b["res"] in ("Kazandı", "Kaybetti")]
    curve, peak, drop, total = [], budget, 0.0, budget
    for b in sorted(done, key=lambda b: b["at"]):
        total += bet_net(b)
        peak = max(peak, total)
        drop = max(drop, peak - total)
        curve.append((b["at"], total - budget))
    staked = sum(b["stake"] for b in done)
    won, lost = sum(max(bet_net(b), 0) for b in done), -sum(min(bet_net(b), 0) for b in done)
    return {"n": len(done), "open": sum(b["res"] == "Bekliyor" for b in bets), "open_stake": sum(b["stake"] for b in bets if b["res"] == "Bekliyor"),
            "staked": staked, "won": won, "lost": lost, "net": won - lost, "bank": budget + won - lost,
            "roi": (won - lost) / budget * 100 if budget else 0.0, "yield": (won - lost) / staked * 100 if staked else 0.0,
            "rate": sum(b["res"] == "Kazandı" for b in done) / len(done) * 100 if done else 0.0, "drawdown": drop, "curve": curve}


def bank_limits(bets, bank, now=None):
    """Limit durumu. Kayıp telafisi için tutar artırma önerilmez; tersine uyarılır."""
    import datetime as _dt
    now = now or _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=3)))
    day = lambda b: (_match_datetime(b["at"]) or now).date()
    today = [b for b in bets if day(b) == now.date()]
    week = [b for b in bets if (now.date() - day(b)).days < 7]
    staked = sum(b["stake"] for b in today if b["res"] != "İptal")
    lost_day, lost_week = -sum(bet_net(b) for b in today), -sum(bet_net(b) for b in week)
    why = []
    if staked >= bank["daily"] > 0:
        why.append(f"günlük bahis limitin doldu ({staked:,.0f} / {bank['daily']:,.0f} TL)")
    if lost_day >= bank["day_loss"] > 0:
        why.append(f"günlük zarar limitine ulaştın ({lost_day:,.0f} / {bank['day_loss']:,.0f} TL)")
    if lost_week >= bank["week_loss"] > 0:
        why.append(f"haftalık zarar limitine ulaştın ({lost_week:,.0f} / {bank['week_loss']:,.0f} TL)")
    return {"blocked": bool(why), "why": why, "staked": staked, "left": max(0.0, bank["daily"] - staked), "lost_day": lost_day, "lost_week": lost_week}


def suggest_stake(p, odds, bank, current, left):
    """Önerilen üst sınır: sabit oran ya da çeyrek Kelly; hiçbir zaman kasanın %2'sini ve günlük limiti aşmaz."""
    if p * odds <= 1 or current <= 0:
        return 0.0
    flat = current * 0.01
    amount = flat if bank["mode"] == "Sabit %1" else min((p * odds - 1) / (odds - 1) * 0.25, 0.02) * current
    if p < 0.10:
        amount = min(amount, current * 0.005)
    return max(0.0, min(amount, left))


def value_proven(cls="🟢 Güçlü Value"):
    """Bu sınıftaki bahisler geçmiş sınavda (hata payı düşülünce) kâr etti mi?"""
    rows = ((st.session_state.get("_engine") or {}).get("value") or {}).get("rows") or []
    row = next((r for r in rows if r["Sınıf"] == cls), None)
    return None if not row else row["Gerçek getiri %"] - row["± hata"] > 0


# ── Kupon matematiği ──
def joint_probability(d, labels):
    """Aynı maçtaki birden çok seçimin BİRLİKTE tutma olasılığı (ilk yarı × ikinci yarı dağılımından, bağımsızlık varsayılmaz)."""
    sm = d.get("score_model")
    if not sm:
        return None
    adjust = (d.get("engine") or {}).get("adjust") or {}
    state, combo = adjust.get("state") or {}, adjust.get("combo") or {}
    side = lambda h, a: "1" if h > a else "2" if h < a else "X"
    second = {s: score_mat(sm["second_half_xg_home"] * state.get(s, (1, 1))[0], sm["second_half_xg_away"] * state.get(s, (1, 1))[1],
                           min(7, sm["max_goals_per_half"])) for s in "1X2"}
    total = hit = 0.0
    memo = {}
    for (hh, ha), p1 in sm["ht_mat"].items():
        if p1 < 1e-4:
            continue
        s = side(hh, ha)
        for (x, y), p2 in second[s].items():
            fh, fa = hh + x, ha + y
            p = p1 * p2 * combo.get(f"{s}/{side(fh, fa)}", 1.0)
            total += p
            key = (fh, fa, hh, ha)
            if key not in memo:
                memo[key] = all(settle_pick(k, fh, fa, hh, ha) for k in labels)
            hit += p * memo[key]
    return hit / total if total else None


def price_pick(p, mdata):
    """Seçime gerçek oran ekler (önce senin girdiğin iddaa oranı)."""
    d = next((x for x in mdata.values() if match_name(x) == p["match"]), None)
    if not d:
        return p
    label = {"(1)": "MS 1", "(X)": "MS X", "(2)": "MS 2"}.get(p["pick"][-3:], p["pick"])
    price = user_price(d, label) or p.get("odds") or (market_book(d).get(label) or (None,))[0]
    return dict(p, odds=price)


def coupon_math(picks, mdata=None):
    """Kuponun olasılığı, oranı ve EV'si. Aynı maçtan seçimler birlikte hesaplanır; oranı bilinmeyen varsa EV verilmez."""
    picks = [price_pick(p, mdata) for p in picks] if mdata else picks
    groups = {}
    for p in picks:
        groups.setdefault(p["match"], []).append(p)
    chance, related = 1.0, False
    for name, items in groups.items():
        if len(items) == 1:
            chance *= items[0]["pct"] / 100.0
            continue
        related = True
        d = next((x for x in (mdata or {}).values() if match_name(x) == name), None)
        joint = joint_probability(d, [i["pick"] for i in items]) if d else None
        if joint is None:
            return None
        chance *= joint
    missing = sum(not p.get("odds") for p in picks)
    odds = math.prod(p["odds"] for p in picks) if not missing else None
    return {"chance": chance, "odds": odds, "missing": missing, "related": related, "fair": 1 / max(chance, 1e-9),
            "ev": chance * odds - 1 if odds else None, "risk": risk_level(chance)}


def coupon_summary_box(picks, stake=100.0):
    m = coupon_math(picks, st.session_state.get("mdata") or {})
    if not m:
        st.caption("Bu seçimler birlikte hesaplanamadı.")
        return
    stat_grid([("Kazanma olasılığı", f"%{m['chance'] * 100:.3g}"),
               ("Toplam oran", f"{m['odds']:.2f}" if m["odds"] else "oran eksik"), ("Adil oran", f"{m['fair']:.2f}"),
               ("Beklenen değer", f"%{m['ev'] * 100:+.1f}" if m["ev"] is not None else "—"),
               (f"{stake:.0f} TL tutarsa", f"{m['odds'] * stake:,.0f} TL" if m["odds"] else "—"),
               ("Olası kayıp", f"{stake:.0f} TL"), ("Risk", m["risk"])])
    if m["missing"]:
        st.caption(f"{m['missing']} seçimin gerçek oranı bulunamadı; bu yüzden toplam oran ve beklenen değer hesaplanmadı. "
                   "iddaa oranlarını aşağıdaki oyna bölümünden girebilirsin.")
    elif m["ev"] < 0:
        st.caption("⚠️ Beklenen değer eksi: bu oranlarla uzun vadede kaybettirir.")
    if m["related"]:
        st.caption("Aynı maçtaki seçimler birbirine bağlıdır; olasılık birlikte hesaplandı. Bahis sitesi bu birleşimi farklı oranla verebilir.")


# ── Canlı ──
def espn_live_stats(comp, sides):
    """ESPN anlık istatistikleri; olmayan alan listeye girmez (0 ya da %50 diye uydurulmaz)."""
    names = {"possessionPct": "possession", "totalShots": "shots", "shotsOnTarget": "shots_on", "wonCorners": "corners", "foulsCommitted": "fouls"}
    out = {}
    for s, x in (("home", "h"), ("away", "a")):
        for item in sides[s].get("statistics") or []:
            if item.get("name") in names:
                v = _safe_float(str(item.get("displayValue", "")).replace("%", ""))
                if v is not None:
                    out[f"{names[item['name']]}_{x}"] = v
    if out or comp.get("details"):
        ids = {str((sides[s].get("team") or {}).get("id")): x for s, x in (("home", "h"), ("away", "a"))}
        for x in "ha":
            out[f"red_{x}"] = sum(bool(e.get("redCard")) for e in comp.get("details") or [] if ids.get(str((e.get("team") or {}).get("id"))) == x)
    return out


def live_feed(m):
    """Sofascore varsa o, yoksa ESPN. Döner: (istatistikler, kaynak, gerçekten gelen alanlar)."""
    _ev, raw = fetch_sofascore_live_event(m["homeTeam"]["name"], m["awayTeam"]["name"])
    stats = parse_live_stats(raw)
    if raw and raw.get("statistics"):
        return stats, "Sofascore", {k for k, v in stats.items() if v and not (k.startswith("possession") and v == 50)}
    espn = m.get("_live") or {}
    stats.update(espn)
    return stats, "ESPN" if espn else None, set(espn)


def live_outlook(m, stats, have, hf, af):
    """Kalan süre, skor, kırmızı kart ve isabetli şutla maçın geri kalanı."""
    gf = lambda f, k, base: float(f.get(k) or base) if f else base
    h, a = (int((m["score"]["fullTime"] or {}).get(k) or 0) for k in ("home", "away"))
    minute = max(1, min(90, calc_live_minute(m)))
    lh, la = (gf(hf, "avg_gf", 1.45) + gf(af, "avg_gc", 1.45)) / 2, (gf(af, "avg_gf", 1.15) + gf(hf, "avg_gc", 1.15)) / 2
    lh, la = (lh * 6 + 1.45 * 4) / 10, (la * 6 + 1.15 * 4) / 10
    first = 0.447  # gerçek arşiv: gollerin %44,7'si ilk yarıda
    gone = first * minute / 47 if minute <= 45 else first + (1 - first) * (minute - 45) / 49
    left = max(0.01, 1 - gone)
    if {"shots_on_h", "shots_on_a"} <= have and minute >= 15:
        for x, lam in (("h", lh), ("a", la)):  # bir gole ortalama 3,14 isabetli şut düşer
            want = lam * gone * 3.14
            k = float(np.clip(((stats[f"shots_on_{x}"] + 3) / (want + 3)) ** 0.5, 0.8, 1.25))
            lh, la = (lh * k, la) if x == "h" else (lh, la * k)
    rh, ra = int(stats.get("red_h") or 0), int(stats.get("red_a") or 0)
    lh, la = lh * 0.7 ** rh * 1.2 ** ra, la * 0.7 ** ra * 1.2 ** rh
    x, y = _pmf([lh * left])[0], _pmf([la * left])[0]
    final = {(h + i, a + j): float(x[i] * y[j]) for i in range(9) for j in range(9)}
    share = lambda f: sum(p for (u, v), p in final.items() if f(u, v))
    return {"minute": minute, "score": (h, a), "left": lh * left + la * left, "red": (rh, ra),
            "p": {"Gol olur": share(lambda u, v: u + v > h + a), "2 gol daha": share(lambda u, v: u + v > h + a + 1), "MS KG VAR": share(lambda u, v: u and v),
                  "1.5 Üst": share(lambda u, v: u + v > 1), "2.5 Üst": share(lambda u, v: u + v > 2), "3.5 Üst": share(lambda u, v: u + v > 3),
                  "MS 1": share(lambda u, v: u > v), "MS X": share(lambda u, v: u == v), "MS 2": share(lambda u, v: u < v)}}


def align_live(lp, m, stats, have, hf, af):
    """Canlı ekrandaki eski panellerin gol yüzdelerini tek hesaba (live_outlook) bağlar."""
    out = live_outlook(m, stats, have, hf, af)
    p = out["p"]
    lp = dict(lp, p_next_goal=round(p["Gol olur"] * 100, 1), p_kg_var=round(p["MS KG VAR"] * 100, 1), expected_remaining=round(out["left"], 2))
    for k, label in (("15", "1.5 Üst"), ("25", "2.5 Üst"), ("35", "3.5 Üst")):
        lp[f"o{k}"], lp[f"u{k}"] = round(p[label] * 100, 1), round(100 - p[label] * 100, 1)
    return lp


def live_freshness(m):
    """Veri güncel mi? Dakika 4 dakikadır ilerlemiyorsa ya da çekim eskiyse uyarı metni döner."""
    seen, now = st.session_state.setdefault("_live_seen", {}), time.time()
    sign = (calc_live_minute(m), str(m["score"]["fullTime"]))
    old = seen.get(m["id"])
    if not old or old[0] != sign:
        seen[m["id"]] = old = (sign, now)
    age = now - m.get("_fetched", now)
    if age > 120:
        return f"Veri {age / 60:.0f} dakika önce çekildi; yenilemeden bu yüzdelere güvenme."
    if m.get("status") == "IN_PLAY" and sign[0] < 90 and now - old[1] > 240:
        return f"Kaynaktaki dakika {(now - old[1]) / 60:.0f} dakikadır değişmiyor; veri donmuş olabilir."
    return None


def render_live_outlook(m, stats, source, have, hf, af):
    out, stale = live_outlook(m, stats, have, hf, af), live_freshness(m)
    st.markdown("**Kalan sürede ne olur?**")
    if stale:
        st.error("⏱️ " + stale)
    names = {"MS KG VAR": "Karşılıklı gol", "1.5 Üst": "1,5 Üst biter", "2.5 Üst": "2,5 Üst biter", "3.5 Üst": "3,5 Üst biter"}
    stat_grid([(names.get(k, k), f"%{v * 100:.0f}") for k, v in out["p"].items()])
    missing = [n for k, n in (("possession_h", "topla oynama"), ("shots_on_h", "isabetli şut"), ("corners_h", "korner"), ("dangerous_h", "tehlikeli atak"))
               if k not in have]
    st.caption(f"İstatistik kaynağı: {source or 'yok'} · kalan gol beklentisi {out['left']:.2f}"
               + (f" · kırmızı kart {out['red'][0]}-{out['red'][1]}" if sum(out["red"]) else "")
               + (f" · veri yok: {', '.join(missing)}" if missing else "") + (" · takım formu yok, lig ortalaması kullanıldı" if not (hf and af) else ""))
    if stale or not (hf and af):
        return
    preds = store()["preds"]  # 15 dakikalık her dilim için bir kez, sonradan değişmez
    pid = f"{m.get('_curated_key')}|{str(m.get('utcDate'))[:10]}|{m['homeTeam']['name']} — {m['awayTeam']['name']}|canlı{out['minute'] // 15}"
    if pid not in preds and out["minute"] < 88:
        keep = {k: round(v, 4) for k, v in out["p"].items() if k in ALL_MARKETS and 0.02 < v < 0.98}
        preds[pid] = {"made": _now_iso(), "utc": m.get("utcDate", ""), "stage": "canlı", "key": m.get("_curated_key"), "league": m.get("_curated_league_name", ""),
                      "home": m["homeTeam"]["name"], "away": m["awayTeam"]["name"], "event": [None, None], "weak": False,
                      "live": [out["minute"], *out["score"]], "p": {"final": keep}, "odds": {}, "res": None}
        store_save()


# ── Ekranlar ──
def stat_grid(items):
    st.markdown('<div class="st-grid">' + "".join(
        f'<div class="st-box"><div>{label}</div><b>{value}</b></div>' for label, value in items) + "</div>",
        unsafe_allow_html=True)


def _blank():
    """Boş hücrelerde 'None' yerine '—' (eski Streamlit sürümünde bu seçenek yoksa atlanır)."""
    import inspect
    return {"placeholder": "—"} if "placeholder" in inspect.signature(st.data_editor).parameters else {}


def home_metrics(mdata):
    bank, bets = bank_settings(), store()["bets"]
    s = bank_stats(bets, bank["budget"])
    rows = [r for d in mdata.values() for r in value_rows(d)] if mdata else []
    events = prediction_events(store()["preds"])
    single = [e for e in events if e["p"] >= 0.5]
    stat_grid([("Analiz edilen maç", len(mdata or {})), ("Value bulunan", sum(r["cls"] in VALUE_CLASSES[:3] for r in rows)),
               ("Güçlü value", sum(r["cls"] == VALUE_CLASSES[0] for r in rows)), ("Açık kupon", s["open"]),
               ("Kasa", f"{s['bank']:,.0f} TL"), ("Net", f"{s['net']:+,.0f} TL"),
               ("Tahmin başarısı", f"%{np.mean([e['hit'] for e in single]) * 100:.0f}" if len(single) >= 20 else "veri az")])


def _value_exam_note():
    V = (st.session_state.get("_engine") or {}).get("value") or {}
    row = next((r for r in V.get("rows", []) if r["Sınıf"] == VALUE_CLASSES[0]), None)
    if row and row["Gerçek getiri %"] <= 0:
        st.warning(f"**Dikkat:** geçmiş {V['n']} maçlık sınavda 'Güçlü Value' görünen {row['Bahis']} bahis %{row['Gerçek getiri %']:+.1f} getirdi. "
                   "Yani bu etiket tek başına para kazandırmadı; bahsi önce kâğıt üzerinde izle.")
    elif row:
        st.info(f"Geçmiş sınavda 'Güçlü Value' sınıfı {row['Bahis']} bahiste %{row['Gerçek getiri %']:+.1f} (±{row['± hata']:.1f}) getirdi.")
    elif not V.get("n"):
        st.caption("Değer sınavı bu oturumda yapılamadı (geçmiş oran verisi gelmedi); 'Value' etiketlerini kanıtlanmış sayma.")


def render_radar(mdata):
    rows = [r for d in mdata.values() if _coupon_is_upcoming(d["match"]) for r in value_rows(d)]
    no_price = sum(not market_book(d) for d in mdata.values() if _coupon_is_upcoming(d["match"]))
    _value_exam_note()
    c1, c2, c3 = st.columns([2, 1, 1], vertical_alignment="bottom")
    classes = c1.multiselect("Sınıf", VALUE_CLASSES, default=list(VALUE_CLASSES[:4]), key="radar_cls")
    groups = c2.selectbox("Bahis türü", ["Tümü"] + sorted({(ALL_MARKETS.get(r["label"]) or ("Skor ve İY/MS",))[0] for r in rows}), key="radar_group")
    only_model = c3.toggle("Yalnız modelin avantaj gördükleri", key="radar_model", help="Piyasanın onaylamadıkları dahil. Geçmişte bunlar kaybettirdi.")
    shown = [r for r in rows if r["cls"] in classes and (groups == "Tümü" or (ALL_MARKETS.get(r["label"]) or ("Skor ve İY/MS",))[0] == groups)
             and (not only_model or (r["model_ev"] or 0) > 0)]
    shown.sort(key=lambda r: (VALUE_CLASSES.index(r["cls"]), -r["trust"], -r["ev"]))
    if not rows:
        st.info("Gerçek oranı bulunan, başlamamış maç yok. Oranı olmayan maç için değer hesaplanmaz; iddaa oranını aşağıdan girebilirsin.")
    elif not shown:
        st.info("Bu filtreye uyan bahis yok.")
    else:
        pct = lambda v: round(v * 100, 1) if v is not None else None
        df = pd.DataFrame([{"Maç": r["Maç"], "Bahis türü": r["Bahis"], "Value": r["cls"], "EV": pct(r["ev"]), "Güvenilir olasılık": pct(r["p"]),
                            "Gerçek oran": r["odds"], "iddaa oranı": user_price(mdata[r["mid"]], r["label"]) if r["mid"] in mdata else None,
                            "Adil oran": round(r["fair"], 2), "Güven": r["conf"], "Risk": r["risk"], "Lig": r["Lig"], "Saat": r["Saat"],
                            "Yalnız model": pct(r["own"]), "Piyasa (marjsız)": pct(r["market"]), "Yalnız model EV": pct(r["model_ev"]),
                            "Oran kaynağı": r["book"], "Not": r["note"]} for r in shown[:150]])
        ver = st.session_state.setdefault("_radar_ver", 0)
        as_pct = lambda n: st.column_config.NumberColumn(n, format="%.1f%%")
        edited = st.data_editor(df, hide_index=True, use_container_width=True, key=f"radar_{ver}", height=min(560, 40 + 35 * len(df)), **_blank(),
                                disabled=[c for c in df.columns if c != "iddaa oranı"],
                                column_config={c: as_pct(c) for c in ("Güvenilir olasılık", "EV", "Yalnız model", "Piyasa (marjsız)", "Yalnız model EV")}
                                | {"iddaa oranı": st.column_config.NumberColumn("iddaa oranı ✏️", min_value=1.01, max_value=1000.0, step=0.01, format="%.2f"),
                                   "Gerçek oran": st.column_config.NumberColumn(format="%.2f"), "Adil oran": st.column_config.NumberColumn(format="%.2f")})
        changed = False
        for r, old, new in zip(shown, df["iddaa oranı"], edited["iddaa oranı"]):
            old, new = (None if v is None or pd.isna(v) else float(v) for v in (old, new))
            if old != new:
                changed = True
                box, k = st.session_state.setdefault("user_odds", {}), f"{r['Maç']}|{r['label']}"
                box.pop(k, None) if new is None else box.__setitem__(k, new)
        if changed:
            st.session_state["_radar_ver"] = ver + 1
            st.rerun()
        st.caption(f"{min(len(shown), 150)} bahis · '**iddaa oranı ✏️**' sütununa sitede gördüğün oranı yaz, EV ona göre yeniden hesaplanır. "
                   "EV, piyasayı temel alan güvenilir olasılıkla hesaplanır; 'Yalnız model EV' sadece bilgi içindir.")
    if no_price:
        st.caption(f"{no_price} maçın gerçek oranı hiçbir kaynakta yok; bu maçlara değer hesabı yapılmadı.")
    names = {match_name(d): d for d in mdata.values()}
    pick = st.selectbox("Maçın ayrıntısını aç", ["—"] + list(names), key="radar_open")
    if pick != "—":
        d = names[pick]
        render_match_summary(d)
        render_value_detail(d, where="radar")
        render_deep(d, where="radar")


def render_value_detail(d, where="detay"):
    """Maçın bütün bahis türleri; oranı olmayanlara sen iddaa oranı girebilirsin."""
    if d.get("form_missing") or not d.get("top_ms"):
        st.caption("Bu maç için olasılık hesaplanamadı.")
        return
    probs, values = model_probs(d), {r["label"]: r for r in value_rows(d)}
    hist = store()["odds"].get(f"{d.get('curated_key')}|{str(d['match'].get('utcDate'))[:10]}|{match_name(d)}") or []
    raw = d.get("raw_odds") or {}
    first = raw.get("open")
    start = [first["o1"], first["ox"], first["o2"]] if first else hist[0][1:4] if len(hist) > 1 else None
    if start and raw.get("o1"):
        move = lambda a, b: f"{a:.2f} → {b:.2f} " + ("↓" if b < a - 0.01 else "↑" if b > a + 0.01 else "=")
        st.markdown("**Oran hareketi:** " + " · ".join(f"{n} {move(float(a), float(raw[k]))}" for n, a, k in zip("1X2", start, ("o1", "ox", "o2"))))
        st.caption("Düşen oran, paranın o tarafa aktığını gösterir.")
    else:
        st.caption("Oran hareketi: açılış oranı kaynakta yok.")
    labels = list(ALL_MARKETS) + [f"İY/MS {k}" for k in _COMBOS] + [f"MS {h}-{a}" for (h, a), _p in (d.get("top_ms") or [])[:10]]
    labels += [k for k in values if k not in labels]
    pct = lambda v: round(v * 100, 1) if v is not None else None
    df = pd.DataFrame([{"Tür": (ALL_MARKETS.get(k) or ("Skor ve İY/MS",))[0], "Bahis": _iddaa_market(k), "Güvenilir olasılık": pct(probs["final"].get(k)),
                        "Yalnız model": pct(probs["own"].get(k)), "Piyasa (marjsız)": pct(probs["market"].get(k)),
                        "Adil oran": round(1 / max(probs["final"].get(k) or 1e-6, 1e-6), 2), "Gerçek oran": (market_book(d).get(k) or (None,))[0],
                        "iddaa oranı": user_price(d, k), "EV": pct(values[k]["ev"]) if k in values else None,
                        "Value": values[k]["cls"] if k in values else "oran yok"} for k in labels])
    ver = st.session_state.setdefault("_detail_ver", 0)
    as_pct = lambda: st.column_config.NumberColumn(format="%.1f%%")
    edited = st.data_editor(df, hide_index=True, use_container_width=True, key=f"vd_{where}_{d['match']['id']}_{ver}", height=420, **_blank(),
                            disabled=[c for c in df.columns if c != "iddaa oranı"],
                            column_config={c: as_pct() for c in ("Güvenilir olasılık", "Yalnız model", "Piyasa (marjsız)", "EV")}
                            | {"iddaa oranı": st.column_config.NumberColumn("iddaa oranı ✏️", min_value=1.01, max_value=1000.0, step=0.01, format="%.2f")})
    changed = False
    for k, old, new in zip(labels, df["iddaa oranı"], edited["iddaa oranı"]):
        old, new = (None if v is None or pd.isna(v) else float(v) for v in (old, new))
        if old != new:
            changed = True
            box, key = st.session_state.setdefault("user_odds", {}), f"{match_name(d)}|{k}"
            box.pop(key, None) if new is None else box.__setitem__(key, new)
    if changed:
        st.session_state["_detail_ver"] = ver + 1
        st.rerun()


def add_bet(kind, picks, odds, stake, chance, mdata=None, text=""):
    info = {match_name(d): d for d in (mdata or {}).values()}
    rows = []
    for p in picks:
        d = info.get(p["match"])
        if not d:
            continue
        m = d["match"]
        rows.append({"match": p["match"], "pick": p["pick"], "pct": round(float(p["pct"]), 3), "odds": p.get("odds"), "home": m["homeTeam"]["name"],
                     "away": m["awayTeam"]["name"], "utc": m.get("utcDate", ""), "key": d.get("curated_key"), "league": d.get("league_name", ""), "res": None,
                     **({"player": p["player"], "event": p["event"]} if p.get("player") else {})})
    store()["bets"].append({"at": _now_iso(), "kind": kind, "text": text or " / ".join(f"{p['match']}: {_iddaa_market(p['pick'])}" for p in picks),
                            "picks": rows, "odds": float(odds), "stake": float(stake), "chance": float(chance), "res": "Bekliyor"})
    store_save()


def render_bank():
    bank, bets = bank_settings(), store()["bets"]
    with st.expander("⚙️ Kasa ve limitler", expanded=not bets):
        c = st.columns(4)
        new = {"budget": c[0].number_input("Toplam bahis bütçesi (TL)", 0.0, value=float(bank["budget"]), step=100.0, key="bk_budget"),
               "daily": c[1].number_input("Günlük bahis limiti (TL)", 0.0, value=float(bank["daily"]), step=10.0, key="bk_daily"),
               "day_loss": c[2].number_input("Günlük zarar limiti (TL)", 0.0, value=float(bank["day_loss"]), step=10.0, key="bk_dloss"),
               "week_loss": c[3].number_input("Haftalık zarar limiti (TL)", 0.0, value=float(bank["week_loss"]), step=10.0, key="bk_wloss"),
               "mode": st.radio("Tutar önerisi", ["Sabit %1", "Çeyrek Kelly (en çok %2)"], index=0 if bank["mode"] == "Sabit %1" else 1, horizontal=True, key="bk_mode")}
        if any(bank[k] != v for k, v in new.items()):
            bank.update(new)
            store_save()
    s, lim = bank_stats(bets, bank["budget"]), bank_limits(bets, bank)
    if lim["blocked"]:
        st.error("🛑 Bugünlük dur: " + "; ".join(lim["why"]) + ". Kaybı geri almak için tutarı artırma.")
    stat_grid([("Güncel kasa", f"{s['bank']:,.0f} TL"), ("Net", f"{s['net']:+,.0f} TL"), ("Toplam oynanan", f"{s['staked']:,.0f} TL"),
               ("Kazanç", f"{s['won']:,.0f} TL"), ("Kayıp", f"{s['lost']:,.0f} TL"), ("ROI (kasaya göre)", f"%{s['roi']:+.1f}"),
               ("Yield (oynanana göre)", f"%{s['yield']:+.1f}"), ("Kazanma oranı", f"%{s['rate']:.0f}" if s["n"] else "—"),
               ("En büyük düşüş", f"{s['drawdown']:,.0f} TL"), ("Bugün oynanan", f"{lim['staked']:,.0f} / {bank['daily']:,.0f} TL"),
               ("Açık kupon", f"{s['open']} ({s['open_stake']:,.0f} TL)")])
    if len(s["curve"]) >= 2:
        st.markdown("**Zaman içinde kâr / zarar (TL)**")
        st.line_chart(pd.DataFrame({"Net": [v for _t, v in s["curve"]]}, index=pd.to_datetime([t for t, _v in s["curve"]])), height=220)


def render_performance():
    preds = store()["preds"]
    c1, c2, c3 = st.columns(3, vertical_alignment="bottom")
    if c1.button("🔄 Sonuçları güncelle", use_container_width=True, key="perf_settle"):
        with st.spinner("Sonuçlar aranıyor..."):
            done = settle_store()
            ledger_settle()
        st.toast(f"{done} kayıt sonuçlandı.")
    import json
    c2.download_button("⬇️ Tüm verimi yedekle", json.dumps(dict(store(), ledger=ledger_load()), ensure_ascii=False), "betanalyst_veri.json",
                       use_container_width=True, key="perf_down")
    with c3.popover("⬆️ Yedeği yükle", use_container_width=True):
        up = st.file_uploader("betanalyst_veri.json", type=["json"], key="perf_up")
        if up is not None and st.session_state.get("_store_loaded") != up.file_id:
            try:
                data, now = json.load(up), store()
                for k, v in data.get("preds", {}).items():
                    now["preds"].setdefault(k, v)
                have = {(b["at"], b["text"]) for b in now["bets"]}
                now["bets"].extend(b for b in data.get("bets", []) if (b["at"], b["text"]) not in have)
                now["bank"].update(data.get("bank", {}))
                ids = {r["id"] for r in ledger_load()}
                ledger_load().extend(r for r in data.get("ledger", []) if r["id"] not in ids)
                store_save()
                ledger_save(ledger_load())
                st.session_state["_store_loaded"] = up.file_id
                st.success("Yedek birleştirildi.")
            except (ValueError, KeyError, TypeError, AttributeError):
                st.error("Dosya okunamadı.")
    if st.session_state.get("_store_error"):
        st.warning("Veri diske yazılamıyor; kapatmadan önce yedek al.")
    st.caption("Streamlit Cloud yeniden başlayınca kayıtlar silinebilir; yedeği düzenli indir.")
    events = prediction_events(preds)
    wait = sum(not p["res"] for p in preds.values())
    st.markdown(f"**{len(preds)}** kayıtlı maç tahmini · **{wait}** sonucu bekleniyor · **{len(events)}** sonuçlanan bahis tahmini")
    if len(events) < 30:
        st.info("Ölçüm için en az birkaç günlük sonuç birikmeli. Maçları çektikçe tahminler kendiliğinden kaydedilir.")
        return
    if len({(e["utc"], e["league"]) for e in events}) < 100:
        st.caption("Henüz az maç var; sayılar şansla büyük oynar.")
    fmt = lambda v, s="{:+.1f}": s.format(v) if v is not None else "—"

    def rows(key, name, data):
        out = []
        for g in sorted({e[key] for e in data}):
            m = measure([e for e in data if e[key] == g])
            out.append({name: g, "Tahmin": m["n"], "Beklenen %": round(m["expected"], 1), "Gerçekleşen %": round(m["actual"], 1), "Brier": round(m["brier"], 4),
                        "Log loss": round(m["logloss"], 4), "Value bahis": m["bets"], "ROI %": fmt(m["roi"]), "CLV %": fmt(m["clv"])})
        return out
    st.markdown("**Hangi görüş daha isabetli?**")
    compare = []
    same = {(e["utc"], e["league"], e["label"]) for e in prediction_events(preds, "market")}
    for src, name in (("own", "Yalnız model"), ("market", "Piyasa (marjsız)"), ("final", "Güvenilir karışım")):
        m = measure([e for e in prediction_events(preds, src) if (e["utc"], e["league"], e["label"]) in same and e["stage"] != "canlı"])
        if m:
            compare.append({"Model": name, "Tahmin": m["n"], "Brier": round(m["brier"], 4), "Log loss": round(m["logloss"], 4)})
    if compare:
        st.dataframe(pd.DataFrame(compare), hide_index=True, use_container_width=True)
        st.caption("Aynı maçlarda karşılaştırma; küçük sayı daha iyidir.")
    for key, name in (("group", "Bahis türü"), ("league", "Lig"), ("stage", "Aşama")):
        table = rows(key, name, events)
        st.markdown(f"**{name} bazında**")
        st.dataframe(pd.DataFrame(table), hide_index=True, use_container_width=True)
        bad = [t[name] for t in table if t["Tahmin"] >= 60 and abs(t["Gerçekleşen %"] - t["Beklenen %"]) >= 5]
        if bad:
            st.warning(f"Tahmini tutmayan: {', '.join(map(str, bad))}. Beklenen ile gerçekleşen en az 5 puan ayrılıyor; bunlara güvenme.")
    cal = calibration_table(events)
    if len(cal) >= 3:
        st.markdown("**Kalibrasyon: model ne dedi, ne oldu?**")
        st.line_chart(pd.DataFrame(cal).set_index("Tahmin %")[["Gerçekleşen %"]].assign(**{"İdeal": [r["Tahmin %"] for r in cal]}), height=260)
        st.caption("Çizgi ideale ne kadar yakınsa yüzdeler o kadar güvenilir.")
    chart = [r for r in rows("group", "Bahis türü", events)]
    st.markdown("**Bahis türüne göre beklenen ve gerçekleşen (%)**")
    st.bar_chart(pd.DataFrame(chart).set_index("Bahis türü")[["Beklenen %", "Gerçekleşen %"]], stack=False, height=260)


def render_value_exam(P):
    V = (P or {}).get("value") or {}
    if not V.get("n"):
        return
    st.markdown("#### Value bahisleri geçmişte kazandırdı mı?")
    st.caption(f"Modelin görmediği {V['n']} gerçek maç, gerçek oranlar, her bahse 1 birim.")
    c1, c2 = st.columns(2)
    for col, title, rows in ((c1, "Güvenilir EV, piyasadaki en iyi oranla", V["rows"]), (c2, "Yalnız modelin EV'si, Bet365 oranıyla", V["model"])):
        col.markdown(f"**{title}**")
        col.dataframe(pd.DataFrame(rows).round(1), hide_index=True, use_container_width=True)
    st.caption(f"1X2 tahmin hatası: yalnız model {V['loss_own']:.4f} · piyasa {V['loss_market']:.4f}. Küçük olan daha isabetlidir. "
               f"Bu yüzden olasılıkta modelin ağırlığı %{V['keep'] * 100:.0f}.")
    if P.get("elo"):
        st.caption(f"Elo katkısı açık: hata {P['elo']['before']:.4f} → {P['elo']['after']:.4f}.")


def render_builder(pool, mdata):
    """Kendi kuponun: aynı maçtan birden çok seçim yapılabilir, bağımlılık hesaba katılır."""
    options = {}
    for name, _h, _a, d in pool:
        probs = model_probs(d)["final"]
        for k in [*ALL_MARKETS, *(f"İY/MS {c}" for c in _COMBOS)]:
            if probs.get(k):
                options[f"{name} · {_iddaa_market(k)} (%{probs[k] * 100:.0f})"] = {"match": name, "pick": k, "pct": probs[k] * 100}
    chosen = st.multiselect("Seçimlerin (yazarak ara)", list(options), key="cp_own")
    picks = [price_pick(options[c], mdata) for c in chosen if c in options]
    if not picks:
        st.info("Maç ya da bahis adı yazarak seçim ekle. Aynı maçtan birden çok seçim yapabilirsin.")
        return None
    _coupon_table(picks)
    coupon_summary_box(picks)
    return picks


# ══════════════════════════════════════════════════════════════════

# SIDEBAR
# ══════════════════════════════════════════════════════════════════
with st.sidebar:
    st.markdown("### ⚙️ Ayarlar")
    _box_adv = st.expander("Analiz ve oran ayarları", expanded=False)
    _box_src = st.expander("Veri kaynakları", expanded=False)
    with _box_src:
        for _name, _ok, _why in (
            ("ESPN · OpenLigaDB · football-data.co.uk", True, "anahtar gerekmez"),
            ("API-Football", bool(AF_KEY_DEFAULT), "alt ligler, canlı maç (AF_KEY)"),
            ("Highlightly", bool(HIGHLIGHTLY_KEY or RAPIDAPI_KEY), "alt ligler (HIGHLIGHTLY_KEY)"),
            ("API Ninjas", bool(API_NINJAS_KEY), "ek fikstür (API_NINJAS_KEY)"),
            ("football-data.org", bool(FD_KEY), "puan durumu (FD_KEY)"),
            ("The Odds API", bool(ODDS_API_KEY_DEFAULT), "gerçek oranlar (ODDS_API_KEY)"),
            ("Groq AI", bool(GROQ_KEY), "yazılı analiz (GROQ_KEY)"),
        ):
            st.markdown(f"{'🟢' if _ok else '⚪'} **{_name}**  \n{_why if _ok else _why + ' — anahtar yok'}")
        if _GROQ_KEY_IS_ORG_ID:
            st.warning("GROQ_KEY alanına org_ ile başlayan organizasyon kimliği girilmiş; gerçek API anahtarı gerekiyor.")
        if _SECRET_LOAD_ERROR and "NotFound" not in str(_SECRET_LOAD_ERROR):
            st.warning("Streamlit Secrets okunamadı (" + _SECRET_LOAD_ERROR + "). Secrets TOML biçimini kontrol et.")

    league_index = []
    if AF_KEY_DEFAULT and _af_is_suspended(AF_KEY_DEFAULT):
        st.warning("API-Football hesabı askıya alınmış; bu kaynak kullanılmıyor.")
    _af_league_rows = []
    _hl_league_rows = []
    if AF_KEY_DEFAULT and not _af_is_suspended(AF_KEY_DEFAULT):
        _af_cache_key = _af_key_fingerprint(AF_KEY_DEFAULT)
        _af_cache = st.session_state.get("_af_league_catalog_cache")
        if (isinstance(_af_cache, dict)
                and _af_cache.get("key") == _af_cache_key
                and time.time() - float(_af_cache.get("saved_at", 0)) < 21600):
            _af_league_rows = _af_cache.get("rows", [])
        else:
            _af_league_rows = af_fetch_all_leagues(AF_KEY_DEFAULT)
            st.session_state["_af_league_catalog_cache"] = {
                "key": _af_cache_key, "saved_at": time.time(), "rows": _af_league_rows
            }
    if HIGHLIGHTLY_KEY or RAPIDAPI_KEY:
        _hl_league_rows = highlightly_fetch_all_leagues(HIGHLIGHTLY_KEY or RAPIDAPI_KEY, RAPIDAPI_KEY)
    if _af_league_rows:
        league_index = build_league_index(_af_league_rows)
    # Her zaman yalnızca tanımlı hedef lig kataloğunu göster; sağlayıcıda bulunmayan
    # kayıtlar Sofascore isim aramasıyla seçilebilir durumda tutulur.
    league_index = merge_league_providers(league_index, _hl_league_rows)

    ALL_LEAGUES_LABEL = "🌍 Tüm ligler"
    sel_league_obj = None
    sel_season_year = None
    sel_code = None
    sel_af_id = None
    sel_highlightly_id = None
    sel_ninjas_code = None
    sel_is_cup = False

    if not league_index:
        st.warning("Lig kataloğu API'lerden alınamadı. Tüm ligler modu yine maç sağlayıcılarını deneyebilir; tek lig seçimi için yedek liste gösteriliyor.")
        _FALLBACK_LEAGUES = {
            "Premier League — England": "PL", "Championship — England": "ELC",
            "La Liga — Spain": "PD", "Bundesliga — Germany": "BL1",
            "Serie A — Italy": "SA", "Ligue 1 — France": "FL1",
            "Eredivisie — Netherlands": "DED", "Primeira Liga — Portugal": "PPL",
            "Brasileirão — Brazil": "BSA", "Champions League — Europe": "CL",
            "Europa League — Europe": "EL",
            "Conference League — Europe": "ECL",
        }
        fallback_options = [ALL_LEAGUES_LABEL] + list(_FALLBACK_LEAGUES.keys())
        fallback_pick = _slot_league.selectbox("Lig / Kapsam", fallback_options, index=0, key="global_league_picker_fallback")
        sel_all_leagues = fallback_pick == ALL_LEAGUES_LABEL
        if not sel_all_leagues:
            sel_label = fallback_pick.split(" — ")[0]
            sel_code = _FALLBACK_LEAGUES[fallback_pick]
        else:
            sel_label = "🌍 Tüm Ligler"
    else:
        filtered_leagues = list(league_index)  # seçim kutusuna yazarak aranabilir
        filtered_leagues.sort(key=lambda l: (
            int(l.get("priority", 2)),
            int(l.get("curated_order", 999)),
        ))

        def _league_option_text(lg):
            return f"{_TR_COUNTRY.get(lg.get('country'), lg.get('country', ''))} · {lg.get('league_name', 'Bilinmeyen Lig')}"

        league_option_labels = [_league_option_text(lg) for lg in filtered_leagues]
        # Çok büyük listede Streamlit selectbox'ı kullanılabilir tut; arama ile tüm kataloğa erişim sürer.
        if len(league_option_labels) > 2500:
            league_option_labels = league_option_labels[:2500]
            filtered_leagues = filtered_leagues[:2500]
        picker_options = [ALL_LEAGUES_LABEL] + league_option_labels
        selected_option = _slot_league.selectbox(
            f"Lig / Kapsam ({len(filtered_leagues)} lig, yazarak ara)",
            picker_options,
            index=0,
            key="global_league_picker",
        )
        sel_all_leagues = selected_option == ALL_LEAGUES_LABEL
        if sel_all_leagues:
            sel_label = "🌍 Tüm Ligler"
        else:
            selected_index = league_option_labels.index(selected_option)
            sel_league_obj = filtered_leagues[selected_index]
            sel_label = sel_league_obj.get("league_name", "Seçilen Lig")

    if sel_league_obj:
        seasons_opts = sel_league_obj.get("all_seasons") or [date.today().year]
        current_season = sel_league_obj.get("current_season")
        default_idx = seasons_opts.index(current_season) if current_season in seasons_opts else 0
        sel_season_year = st.selectbox("📅 Sezon", seasons_opts, index=default_idx)

        sel_code = sel_league_obj.get("fd_code")
        sel_af_id = sel_league_obj.get("af_id")
        sel_highlightly_id = sel_league_obj.get("highlightly_id")
        sel_ninjas_code = sel_league_obj.get("ninjas_code")
        sel_is_cup = sel_league_obj.get("type") == "Cup"
    elif sel_all_leagues:
        sel_season_year = None
        sel_code = None
        sel_af_id = None
        sel_highlightly_id = None
        sel_ninjas_code = None
        sel_is_cup = False

    sel_date = _slot_date.date_input("Tarih", value=date.today(), format="DD.MM.YYYY")
    with _box_adv:
        max_match = st.slider("En fazla maç", 1, 1000, 600, help="Hedef liglerin seçilen tarihte bulunan maçlarını mümkün olduğunca tamamını analiz eder. Çok yüksek sayı analiz süresini ve API isteklerini artırır.")
        n_form    = st.slider("Takım başına son maç sayısı", 5, 15, 10)
        n_h2h     = st.slider("Aralarındaki maç sayısı", 4, 10, 6)
        groq_model = st.selectbox(
            "AI modeli",
            [
                "llama-3.1-8b-instant",
                "llama-3.3-70b-versatile",
                "llama3-70b-8192",
            ],
            help="llama-3.1-8b-instant çok daha hızlı ve rate limit yok gibi. 70B daha derin analiz yapar ama yavaş."
        )
        debug     = st.checkbox("Hata ayıklama bilgisi", value=False)

        odds_api_key = ODDS_API_KEY_DEFAULT

        with st.container():
            apifootball_key = st.text_input(
                "API-Football anahtarı (yedek oran kaynağı)",
                value=AF_KEY_DEFAULT or "",
                type="password",
                placeholder="dashboard.api-football.com → API Key",
            )
        if 'apifootball_key' not in dir():
            apifootball_key = AF_KEY_DEFAULT

        auto_odds = st.checkbox("Oranları otomatik çek", value=True,
            help="The Odds API → erişilebiliyorsa API-Football → fdco.uk CSV → model tahmini sırasıyla dener")
        fetch_special_markets = st.checkbox(
            "İY/MS, skor ve KG oranlarını da çek (ek kota harcar)", value=False,
            help="The Odds API destekliyorsa 1/2, 2/1, doğru skor ve ilk yarı doğru skor oranlarını getirir. Pazar/plan desteği yoksa boş bırakılır. Maç başına ek API kredisi tüketebilir."
        )
        tolerance = st.slider("Benzer oran toleransı (±)", 0.10, 0.60, 0.30, 0.05,
                               help="Geçmiş pattern aramasında kabul edilen oran farkı")
        n_seasons = st.slider("Geçmiş sezon sayısı", 1, 5, 3)
        use_manual_odds = False
        manual_o1 = manual_ox = manual_o2 = None
        with st.container():
            st.caption("Elle oran (hiçbir kaynakta oran yoksa)")
            manual_o1 = st.number_input("1 (Ev Kazanır)", min_value=1.01, max_value=30.0, value=2.0, step=0.01, format="%.2f")
            manual_ox = st.number_input("X (Beraberlik)", min_value=1.01, max_value=30.0, value=3.20, step=0.01, format="%.2f")
            manual_o2 = st.number_input("2 (Dep Kazanır)", min_value=1.01, max_value=30.0, value=3.80, step=0.01, format="%.2f")
            use_manual_odds = st.checkbox("Bu oranları kullan", value=False)


# ══════════════════════════════════════════════════════════════════
# API
# ══════════════════════════════════════════════════════════════════
BASE = "https://api.football-data.org/v4"

def fd_get(path, params=None, _retries=3):
    # football-data.org opsiyonel kaynaktır; anahtar yoksa hızlıca boş yanıt ver.
    if not FD_KEY:
        return {}
    headers = {"X-Auth-Token": FD_KEY}
    url     = f"{BASE}{path}"
    for attempt in range(_retries):
        try:
            r = requests.get(url, headers=headers,
                             params=params or {},
                             timeout=(8, 30))
            if r.status_code == 429:
                wait = 66 if attempt == 0 else 10
                ph = st.empty()
                for i in range(wait, 0, -1):
                    ph.warning(f"⏳ Rate limit — {i}sn bekleniyor...")
                    time.sleep(1)
                ph.empty()
                continue
            if r.status_code == 200:
                if debug: st.caption(f"🐛 {path} → 200")
                return r.json()
            if debug: st.caption(f"🐛 {path} → {r.status_code}")
            return {}
        except requests.exceptions.ReadTimeout:
            if attempt < _retries - 1:
                time.sleep(3 * (attempt + 1))
                continue
            st.warning(f"⚠️ Sunucu yanıt vermedi ({path}) — tekrar dene.")
            return {}
        except requests.exceptions.ConnectionError:
            if attempt < _retries - 1:
                time.sleep(4)
                continue
            st.warning(f"⚠️ Bağlantı hatası ({path})")
            return {}
        except Exception as e:
            if debug: st.caption(f"🐛 fd_get {path}: {e}")
            return {}
    return {}

def api_matches(code, dt, lim):
    d = fd_get(f"/competitions/{code}/matches",
               {"dateFrom": dt, "dateTo": dt, "status": "SCHEDULED,TIMED,POSTPONED"})
    return d.get("matches", [])[:lim]

def api_team_matches(tid, n):
    data = fd_get(
        f"/teams/{tid}/matches",
        {"status": "FINISHED", "limit": n}
    )
    matches = data.get("matches", [])
    matches.sort(key=lambda m: m.get("utcDate", ""), reverse=True)
    return matches[:n]

def api_h2h(mid, n):
    data = fd_get(f"/matches/{mid}/head2head", {"limit": n})
    matches = data.get("matches", [])
    finished = [m for m in matches if m.get("status") == "FINISHED"]
    finished.sort(key=lambda m: m.get("utcDate", ""), reverse=True)
    return finished[:n]

def api_standings(code):
    try: return fd_get(f"/competitions/{code}/standings")["standings"][0]["table"]
    except: return []

def api_scorers(code):
    return fd_get(f"/competitions/{code}/scorers", {"limit": 20}).get("scorers", [])

def find_standing(table, tid):
    for row in table:
        if row["team"]["id"] == tid: 
            return row
    return {}
    
def find_scorer(scorers, tid):
    for s in scorers:
        if s["team"]["id"] == tid: 
            return s["player"]
    return {}

# ── CANLI MAÇ API FONKSİYONLARI ──────────────────────────────────

def api_live_matches(code=None):
    import datetime as _dt

    LIVE_STATUSES = {"IN_PLAY", "PAUSED"}

    params = {"status": "IN_PLAY,PAUSED"}
    if code:
        raw = fd_get(f"/competitions/{code}/matches", params).get("matches", [])
    else:
        raw = fd_get("/matches", params).get("matches", [])

    now_utc = _dt.datetime.utcnow()
    live = []
    for m in raw:
        status = m.get("status", "")
        if status not in LIVE_STATUSES:
            continue

        utc_str = m.get("utcDate", "")
        if utc_str:
            try:
                match_dt = _dt.datetime.strptime(utc_str[:16], "%Y-%m-%dT%H:%M")
                if match_dt > now_utc:
                    continue
                if (now_utc - match_dt).total_seconds() > 3 * 3600:
                    continue
            except:
                pass

        live.append(m)

    return live

def live_matches_all(league_key=None):
    """Seçili ligdeki (veya tüm hedef liglerdeki) canlı maçlar; API-Football + ESPN + Highlightly + football-data.org."""
    import datetime as _dt
    _PROVIDER_DIAGNOSTICS.clear()
    LIVE = ("IN_PLAY", "PAUSED")
    today = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=3))).date()
    keys = [league_key] if league_key else [x["key"] for x in _CURATED_LEAGUE_SPECS]
    rows = []
    if AF_KEY_DEFAULT and not _af_is_suspended(AF_KEY_DEFAULT):
        try:
            r = requests.get(f"{AF_BASE}/fixtures", headers={"x-apisports-key": AF_KEY_DEFAULT},
                             params={"live": "all"}, timeout=20)
            payload = r.json() if r.status_code == 200 else {}
            if payload.get("errors"):
                _record_provider_diagnostic("API-Football canlı", "API hatası", str(payload["errors"])[:160])
            rows += [af_normalize_fixture(fx) for fx in payload.get("response") or []]
        except Exception as exc:
            _record_provider_diagnostic("API-Football canlı", type(exc).__name__)
    af_ok = bool(rows)
    for day in (today - _dt.timedelta(days=1), today):  # gece yarısını aşan maçlar
        rows += espn_day(day.isoformat(), keys)
    if not af_ok and (HIGHLIGHTLY_KEY or RAPIDAPI_KEY):  # ESPN'de olmayan ligler
        for spec in _CURATED_LEAGUE_SPECS:
            if spec["key"] in keys and spec["key"] in ("tr_1lig", "de_3liga", "be_challenger", "ch_superleague",
                                                       "pl_ekstraklasa", "kr_kleague1"):
                hl_name = {"tr_1lig": "1. Lig", "ch_superleague": "Super League"}.get(spec["key"], spec["name"])
                rows += highlightly_fixtures(HIGHLIGHTLY_KEY or RAPIDAPI_KEY, today.isoformat(), _rapid_key=RAPIDAPI_KEY,
                                             league_name=hl_name, country_name=spec["country"])
    if not rows:
        for m in api_live_matches(_CURATED_FD_CODES.get(league_key)):
            rows.append(dict(m, _source="fdorg", _league_name=(m.get("competition") or {}).get("name", ""),
                             _league_country=(m.get("area") or {}).get("name", "")))
    rows = _merge_curated_fixture_rows([m for m in rows if m.get("status") in LIVE], [])
    return [m for m in rows if m["_curated_key"] in keys]


def live_match_context(m, n=10):
    """Canlı maçın takım formları: maç analizindeki aynı geçmiş kaynakları."""
    hid, aid, source = m["homeTeam"]["id"], m["awayTeam"]["id"], m.get("_source")
    lg = next((x for x in league_index if x.get("curated_key") == m["_curated_key"]), {})
    when = _match_datetime(m.get("utcDate"))
    before = str(when.date() if when else date.today())
    rows, h2h, _avg = collect_match_history(m["_curated_key"], lg.get("highlightly_id"), m, source, before, n, 6)
    forms = []
    for r, tid, espn_id in zip(rows, (hid, aid), m.get("_espn_ids") or (None, None)):
        if len(r) < 5 and espn_id:
            r = max(r, espn_team_rows(espn_id, tid, before, n), key=_row_quality)
        if len(r) < 5:
            r = max(r, get_team_matches_dispatch(AF_KEY_DEFAULT, tid, n, source) or [], key=_row_quality)
        forms.append(parse_form(r, tid))
    return forms[0], forms[1], parse_h2h(h2h, hid)


def _live_code(m):
    return _CURATED_FD_CODES.get(m.get("_curated_key"))


def api_live_match_detail(match_id):
    return fd_get(f"/matches/{match_id}")

@st.cache_data(ttl=60, show_spinner=False)
def fetch_sofascore_live_stats(match_id_ss):
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
                          "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1",
            "Accept": "application/json",
            "Referer": "https://www.sofascore.com/",
        }
        r = requests.get(
            f"https://api.sofascore.com/api/v1/event/{match_id_ss}/statistics",
            headers=headers, timeout=20
        )
        if r.status_code == 200:
            return r.json()
        return None
    except:
        return None

@st.cache_data(ttl=60, show_spinner=False)
def fetch_sofascore_live_event(h_name, a_name):
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
                          "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1",
            "Accept": "application/json",
            "Referer": "https://www.sofascore.com/",
        }
        from datetime import date as _date
        today = _date.today().strftime("%Y-%m-%d")
        r = requests.get(
            f"https://api.sofascore.com/api/v1/sport/football/scheduled-events/{today}",
            headers=headers, timeout=20
        )
        if r.status_code != 200:
            return None, None

        events = r.json().get("events", [])
        for ev in events:
            status = ev.get("status", {}).get("type", "")
            if status not in ("inprogress", "halftime"):
                continue
            gh = ev.get("homeTeam", {}).get("name", "")
            ga = ev.get("awayTeam", {}).get("name", "")
            if fuzzy_match_team(gh, h_name) and fuzzy_match_team(ga, a_name):
                ev_id = ev.get("id")
                r2 = requests.get(
                    f"https://api.sofascore.com/api/v1/event/{ev_id}/statistics",
                    headers=headers, timeout=20
                )
                stats_raw = r2.json() if r2.status_code == 200 else {}
                return ev, stats_raw

        return None, None
    except:
        return None, None

def parse_live_stats(stats_raw):
    result = {
        "possession_h": 50, "possession_a": 50,
        "shots_h": 0, "shots_a": 0,
        "shots_on_h": 0, "shots_on_a": 0,
        "dangerous_h": 0, "dangerous_a": 0,
        "corners_h": 0, "corners_a": 0,
        "fouls_h": 0, "fouls_a": 0,
        "yellow_h": 0, "yellow_a": 0,
        "red_h": 0, "red_a": 0,
        "xg_h": 0.0, "xg_a": 0.0,
        "attacks_h": 0, "attacks_a": 0,
    }
    if not stats_raw:
        return result

    stat_map = {
        "Ball possession": ("possession_h", "possession_a"),
        "Total shots": ("shots_h", "shots_a"),
        "Shots on target": ("shots_on_h", "shots_on_a"),
        "Dangerous attacks": ("dangerous_h", "dangerous_a"),
        "Corner kicks": ("corners_h", "corners_a"),
        "Fouls": ("fouls_h", "fouls_a"),
        "Yellow cards": ("yellow_h", "yellow_a"),
        "Red cards": ("red_h", "red_a"),
        "Expected goals": ("xg_h", "xg_a"),
        "Attacks": ("attacks_h", "attacks_a"),
        "Total Shots": ("shots_h", "shots_a"),
        "Shots On Target": ("shots_on_h", "shots_on_a"),
    }

    periods = stats_raw.get("statistics", [])
    stat_list = []
    for p in periods:
        if p.get("period") in ("ALL", "2ND", "1ST"):
            stat_list = p.get("groups", [])
            if p.get("period") == "ALL":
                break

    for group in stat_list:
        for item in group.get("statisticsItems", []):
            name = item.get("name", "")
            if name in stat_map:
                hk, ak = stat_map[name]
                try:
                    hv = item.get("home", "0")
                    av = item.get("away", "0")
                    hv = float(str(hv).replace("%","").strip() or 0)
                    av = float(str(av).replace("%","").strip() or 0)
                    result[hk] = hv
                    result[ak] = av
                except:
                    pass
    return result

def calc_live_goal_probability(live_stats, minute, h_score, a_score, hf, af, league_code=None):
    import math as _math

    fv = lambda d, k, dv=0: d.get(k, dv) if d else dv

    LEAGUE_AVG = {
        "SA":  2.55, "FL1": 2.60, "PD":  2.65,
        "PPL": 2.65, "PL":  2.80, "ELC": 2.75,
        "BL1": 3.10, "DED": 3.10, "CL":  2.80,
        "EL":  2.75, "BSA": 2.50,
    }
    league_avg = LEAGUE_AVG.get(league_code, 2.70)

    elapsed       = max(1, minute)
    is_first_half = elapsed <= 45
    ht_remaining  = max(0, 47 - elapsed) if is_first_half else 0
    ms_remaining  = max(0, 92 - elapsed)
    rem_frac      = ms_remaining / 90.0
    ht_rem_frac   = ht_remaining / 45.0
    total_goals   = h_score + a_score

    form_avg_gf_h = fv(hf, "avg_gf", league_avg * 0.5)
    form_avg_gf_a = fv(af, "avg_gf", league_avg * 0.5)
    form_rate_raw = form_avg_gf_h + form_avg_gf_a
    form_rate = max(league_avg * 0.6, min(league_avg * 1.4, form_rate_raw))

    ht_form_h = fv(hf, "ht_avg_gf", form_avg_gf_h * 0.42)
    ht_form_a = fv(af, "ht_avg_gf", form_avg_gf_a * 0.42)
    ht_form_rate = ht_form_h + ht_form_a

    live_xg_h     = live_stats.get("xg_h", 0) or 0
    live_xg_a     = live_stats.get("xg_a", 0) or 0
    live_xg_total = live_xg_h + live_xg_a

    if live_xg_total > 0.05 and elapsed > 8:
        live_xg_rate = (live_xg_total / elapsed * 90)
        live_xg_rate = min(live_xg_rate, league_avg * 1.8)
        xg_rate = live_xg_rate * 0.50 + form_rate * 0.30 + league_avg * 0.20
    elif total_goals > 0 and elapsed > 10:
        goal_rate_live = total_goals / elapsed * 90
        xg_rate = goal_rate_live * 0.35 + form_rate * 0.40 + league_avg * 0.25
    else:
        xg_rate = form_rate * 0.55 + league_avg * 0.45

    dan_h      = live_stats.get("dangerous_h", 0) or 0
    dan_a      = live_stats.get("dangerous_a", 0) or 0
    shots_h    = live_stats.get("shots_h", 0) or 0
    shots_on_h = live_stats.get("shots_on_h", 0) or 0
    shots_a    = live_stats.get("shots_a", 0) or 0
    shots_on_a = live_stats.get("shots_on_a", 0) or 0

    dan_total = dan_h + dan_a
    if dan_total > 0 and elapsed > 5:
        dan_rate = dan_total / elapsed
        dan_threshold = 0.35 if league_avg < 2.65 else 0.28
        dan_multiplier = min(1.35, 1.0 + max(0, (dan_rate - dan_threshold)) * 0.4)
    else:
        dan_multiplier = 1.0

    if shots_h + shots_a >= 4:
        shot_acc = (shots_on_h + shots_on_a) / (shots_h + shots_a)
        expected_acc = 0.30 if league_avg < 2.65 else 0.35
        shot_mult = min(1.15, 0.92 + (shot_acc - expected_acc) * 0.8)
    else:
        shot_mult = 1.0

    combined_mult = min(1.45, dan_multiplier * shot_mult)

    expected_ms = max(0.05, xg_rate * rem_frac * combined_mult)
    expected_ht = max(0.02, ht_form_rate * ht_rem_frac * combined_mult) if is_first_half and ht_remaining > 0 else 0.0

    if live_xg_h > 0.03 and elapsed > 8:
        exp_h_rate = (live_xg_h / elapsed * 90) * 0.5 + form_avg_gf_h * 0.3 + league_avg * 0.2 * 0.5
        exp_a_rate = (live_xg_a / elapsed * 90) * 0.5 + form_avg_gf_a * 0.3 + league_avg * 0.2 * 0.5
    else:
        exp_h_rate = form_avg_gf_h * 0.6 + league_avg * 0.4 * 0.5
        exp_a_rate = form_avg_gf_a * 0.6 + league_avg * 0.4 * 0.5

    exp_h_rem = max(0.02, exp_h_rate * rem_frac * combined_mult)
    exp_a_rem = max(0.02, exp_a_rate * rem_frac * combined_mult)
    exp_h_ht  = max(0.01, fv(hf, "ht_avg_gf", exp_h_rate * 0.42) * ht_rem_frac * combined_mult)
    exp_a_ht  = max(0.01, fv(af, "ht_avg_gf", exp_a_rate * 0.42) * ht_rem_frac * combined_mult)

    def poi(lam, k):
        lam = max(0.001, lam)
        return _math.exp(-lam) * (lam ** k) / _math.factorial(k)

    def p_at_least(lam, n):
        return max(0.0, 1 - sum(poi(lam, k) for k in range(int(n))))

    cur = total_goals
    market_probs = {}
    for thr in [1.5, 2.5, 3.5, 4.5]:
        needed = thr - cur
        if needed <= 0:
            market_probs[f"o{int(thr*10)}"] = 99.0
            market_probs[f"u{int(thr*10)}"] = 1.0
        else:
            p_over = round(p_at_least(expected_ms, needed) * 100, 1)
            market_probs[f"o{int(thr*10)}"] = p_over
            market_probs[f"u{int(thr*10)}"] = round(100 - p_over, 1)

    ht_market = {}
    if is_first_half and ht_remaining > 0:
        for thr in [0.5, 1.5, 2.5]:
            needed = thr - total_goals
            if needed <= 0:
                ht_market[f"ht_o{int(thr*10)}"] = 99.0
                ht_market[f"ht_u{int(thr*10)}"] = 1.0
            else:
                p_over = round(p_at_least(expected_ht, needed) * 100, 1)
                ht_market[f"ht_o{int(thr*10)}"] = p_over
                ht_market[f"ht_u{int(thr*10)}"] = round(100 - p_over, 1)

        if h_score > 0 and a_score > 0:
            ht_market["ht_kg_var"] = 99.0
        elif h_score > 0:
            ht_market["ht_kg_var"] = round(p_at_least(exp_a_ht, 1) * 100, 1)
        elif a_score > 0:
            ht_market["ht_kg_var"] = round(p_at_least(exp_h_ht, 1) * 100, 1)
        else:
            ht_market["ht_kg_var"] = round(p_at_least(exp_h_ht, 1) * p_at_least(exp_a_ht, 1) * 100, 1)

        ht_market["ht_next_h"] = round(p_at_least(exp_h_ht, 1) * 100, 1)
        ht_market["ht_next_a"] = round(p_at_least(exp_a_ht, 1) * 100, 1)

    if h_score > 0 and a_score > 0:
        p_kg_var = 99.0
    elif h_score > 0:
        p_kg_var = round(p_at_least(exp_a_rem, 1) * 100, 1)
    elif a_score > 0:
        p_kg_var = round(p_at_least(exp_h_rem, 1) * 100, 1)
    else:
        p_kg_var = round(p_at_least(exp_h_rem, 1) * p_at_least(exp_a_rem, 1) * 100, 1)

    total_attacks = dan_h + dan_a + shots_h + shots_a
    momentum_h = max(0, min(100, round((dan_h + shots_on_h * 1.5) / max(1, dan_h + dan_a + shots_on_h + shots_on_a) * 100))) if total_attacks > 0 else 50

    return {
        "elapsed":            elapsed,
        "remaining_min":      ms_remaining,
        "ht_remaining_min":   ht_remaining,
        "is_first_half":      is_first_half,
        "expected_remaining": round(expected_ms, 2),
        "expected_ht":        round(expected_ht, 2),
        "xg_rate_per90":      round(xg_rate, 2),
        "league_avg":         league_avg,
        "p_next_goal":        round(p_at_least(expected_ms, 1) * 100, 1),
        "p_next_h":           round(p_at_least(exp_h_rem, 1) * 100, 1),
        "p_next_a":           round(p_at_least(exp_a_rem, 1) * 100, 1),
        "p_kg_var":           p_kg_var,
        "momentum_h":         momentum_h,
        "dan_multiplier":     round(combined_mult, 2),
        **market_probs,
        **ht_market,
    }

def build_live_prompt(h, a, minute, h_score, a_score, ht_h, ht_a,
                      live_stats, lp, hf, af, h2h, league_code=None):
    fv = lambda d, k, dv=0: d.get(k, dv) if d else dv

    is_ht = lp.get("is_first_half", minute <= 45)
    ht_rem = lp.get("ht_remaining_min", 0)
    ms_rem = lp.get("remaining_min", 0)

    league_desc = {"SA":"Serie A (düşük gol ligi, ort 2.55/maç)","FL1":"Ligue 1 (düşük gol ligi, ort 2.60/maç)","PD":"La Liga (ort 2.65/maç)","BL1":"Bundesliga (yüksek gol ligi, ort 3.10/maç)","DED":"Eredivisie (yüksek gol ligi, ort 3.10/maç)","PL":"Premier League (ort 2.80/maç)"}.get(league_code, f"Lig ort: {lp.get('league_avg',2.70):.2f} gol/maç")
    stat_block = f"""CANLI İSTATİSTİKLER — Dakika {minute}:
  LİG KARAKTERİ: {league_desc}
  Skor: {h} {h_score} – {a_score} {a}{"  (1. Yarı)" if is_ht else "  (2. Yarı / İY: " + str(ht_h) + "-" + str(ht_a) + ")"}
  Top Kontrolü: %{live_stats.get('possession_h',50)} EV — %{live_stats.get('possession_a',50)} DEP
  Şut (İsabetli): {int(live_stats.get('shots_h',0))} ({int(live_stats.get('shots_on_h',0))}) EV — {int(live_stats.get('shots_on_a',0))} ({int(live_stats.get('shots_a',0))}) DEP
  Tehlikeli Atak: {int(live_stats.get('dangerous_h',0))} EV — {int(live_stats.get('dangerous_a',0))} DEP
  xG: {live_stats.get('xg_h',0):.2f} EV — {live_stats.get('xg_a',0):.2f} DEP
  Korner: {int(live_stats.get('corners_h',0))} EV — {int(live_stats.get('corners_a',0))} DEP
  Sarı Kart: {int(live_stats.get('yellow_h',0))} EV — {int(live_stats.get('yellow_a',0))} DEP
  Momentum Skoru (0=dep baskısı, 100=ev baskısı): {lp.get('momentum_h',50)}/100
  Atak Çarpanı: x{lp.get('dan_multiplier',1.0)}"""

    ht_block = ""
    if is_ht and ht_rem > 0:
        ht_block = f"""
İLK YARI KALAN SÜRE ({ht_rem} dk kaldı):
  İY Mevcut Gol: {h_score + a_score} | Beklenen Ek İY Gol: {lp.get('expected_ht', 0)}
  İY 0.5 ÜST: %{lp.get('ht_o5', 0)} | İY 0.5 ALT: %{lp.get('ht_u5', 0)}
  İY 1.5 ÜST: %{lp.get('ht_o15', 0)} | İY 1.5 ALT: %{lp.get('ht_u15', 0)}
  İY 2.5 ÜST: %{lp.get('ht_o25', 0)}
  İY KG VAR: %{lp.get('ht_kg_var', 0)}
  Sonraki İY Gol EV: %{lp.get('ht_next_h', 0)} | Sonraki İY Gol DEP: %{lp.get('ht_next_a', 0)}
  Tarihsel: {h} İY ort gol {fv(hf,'ht_avg_gf',0)} | {a} İY ort gol {fv(af,'ht_avg_gf',0)}
  H2H İY: {h2h.get('ht_hw',0)}G-{h2h.get('ht_dr',0)}B-{h2h.get('ht_aw',0)}M"""

    ms_block = f"""
MAÇ SONU ({ms_rem} dk kaldı):
  Beklenen Ek Gol: {lp.get('expected_remaining', 0)} | Sonraki Gol: %{lp.get('p_next_goal', 0)}
  Sonraki Gol EV: %{lp.get('p_next_h', 0)} | Sonraki Gol DEP: %{lp.get('p_next_a', 0)}
  1.5 ÜST: %{lp.get('o15', 0)} | 2.5 ÜST: %{lp.get('o25', 0)} | 3.5 ÜST: %{lp.get('o35', 0)}
  2.5 ALT: %{lp.get('u25', 0)} | 3.5 ALT: %{lp.get('u35', 0)}
  KG VAR: %{lp.get('p_kg_var', 0)}"""

    form_block = f"""
TARİHSEL FORM:
  {h}: {fv(hf,'form_str','?')} | Ort gol: {fv(hf,'avg_gf',0)} att/{fv(hf,'avg_gc',0)} yedi
     İY ort: {fv(hf,'ht_avg_gf',0)} att/{fv(hf,'ht_avg_gc',0)} yedi | 2Y ort: {fv(hf,'st_avg_gf',0)}/{fv(hf,'st_avg_gc',0)}
     2.5 Üst: {fv(hf,'o25',0)}/{fv(hf,'n',1)} maç | KG VAR: {fv(hf,'btts',0)}/{fv(hf,'n',1)}
  {a}: {fv(af,'form_str','?')} | Ort gol: {fv(af,'avg_gf',0)} att/{fv(af,'avg_gc',0)} yedi
     İY ort: {fv(af,'ht_avg_gf',0)} att/{fv(af,'ht_avg_gc',0)} yedi | 2Y ort: {fv(af,'st_avg_gf',0)}/{fv(af,'st_avg_gc',0)}
     2.5 Üst: {fv(af,'o25',0)}/{fv(af,'n',1)} maç | KG VAR: {fv(af,'btts',0)}/{fv(af,'n',1)}
  H2H: Ort {h2h.get('avg_goals',0)} gol/maç | 2.5 Üst %{h2h.get('o25_pct',0)} | KG VAR %{h2h.get('btts_pct',0)}
     Son İY Skorları: {' '.join(h2h.get('ht_scores',[])[:4])}"""

    iy_section = f"""
### 2. İLK YARI GOL ANALİZİ
{f"İY {ht_rem} dakika kaldı — mevcut: {h_score}-{a_score}" if is_ht and ht_rem > 0 else "İLK YARI TAMAMLANDI — İY skoru: " + str(ht_h) + "-" + str(ht_a)}
{"[Yukarıdaki İY olasılık sayılarını kullan. Kalan süre EXACTLY " + str(ht_rem) + " dakika. Skor " + str(h_score) + "-" + str(a_score) + ". Bu sayıları değiştirme. İY 0.5 Üst/Alt için net karar ver.]" if is_ht and ht_rem > 0 else "[İY skoru " + str(ht_h) + "-" + str(ht_a) + ". 2. yarıda gol beklentisini değerlendir.]"}

İY BAHİS TAVSİYESİ:
{("IY_BAHSI_1: [pazar adı — ör: İY 0.5 Alt veya İY 1.5 Alt veya İY KG YOK — ZATEN OLAN PAZARLARI ÖNERME] — [gerekçe] — GÜVENİLİRLİK: [YÜKSEK/ORTA/DÜŞÜK]" if is_ht and ht_rem > 0 else "IY_BAHSI_1: İY tamamlandı")}
{"IY_BAHSI_2: [pazar adı] — [gerekçe] — GÜVENİLİRLİK: [YÜKSEK/ORTA/DÜŞÜK]" if is_ht and ht_rem > 0 else ""}""" if is_ht else f"""
### 2. İLK YARI SONUCU
İY skoru: {ht_h}-{ht_a} (EV {ht_h}, DEP {ht_a})
[İY sonucunun 2Y gol beklentisine etkisi — hangi takım 2Y'da daha fazla gol arar, neden?]"""

    return f"""Sen bir profesyonel canlı bahis analistisin. Türkçe yaz. Her cümle bu maça özgü olmalı — jenerik yorum yasak.

KRİTİK KURALLAR:
1. Sadece KALAN SÜREYE uygun pazar öner — maç biterken "2.5 Üst" önermek anlamsız.
2. Zaten gerçekleşmiş pazarları ÖNERME — skor 1-1 iken "MS 1.5 Üst" işe yaramaz.
3. TUTARLI OL — aynı maça hem "2.5 Üst" hem "2.5 Alt" önerme, hangisi daha güçlüyse onu seç.
4. Kalan süre {ms_rem}dk, skor {h_score}-{a_score} — buna göre hangi pazarın değeri var düşün.
5. Oran 1.05 olan pazar önerme — %95+ olasılıklı pazarların oran değeri yok.

MAÇ: {h} (EV) vs {a} (DEP) — Dakika: {minute}'
{stat_block}
{ht_block}
{ms_block}
{form_block}

AYNEN bu formatta yaz (başlıkları değiştirme):

### 1. CANLI DURUM ANALİZİ
[Hangi takım baskıda, momentum nerede, istatistik rakamlarını kullanarak 2 cümle]

{iy_section}

### 3. MAÇ SONU GOL BEKLENTİSİ
[xG hızı + form + kalan süreyi harmanlayarak 2.5 Üst/Alt ve KG VAR/YOK için NET karar — "Üst alınır çünkü..." veya "Alt alınır çünkü..." formatında]

### 4. GOL BAHİS TAVSİYELERİ
GOL_BAHSI_1: [pazar] — [gerekçe, max 12 kelime] — GÜVENİLİRLİK: [YÜKSEK/ORTA/DÜŞÜK]
GOL_BAHSI_2: [pazar] — [gerekçe, max 12 kelime] — GÜVENİLİRLİK: [YÜKSEK/ORTA/DÜŞÜK]
GOL_BAHSI_3: [pazar] — [gerekçe, max 12 kelime] — GÜVENİLİRLİK: [YÜKSEK/ORTA/DÜŞÜK]

Pazar seçenekleri: "İY 0.5 ÜST", "İY 0.5 ALT", "İY 1.5 ÜST", "İY 1.5 ALT", "İY 2.5 ÜST", "İY 2.5 ALT", "İY KG VAR", "İY KG YOK",
"2.5 ÜST", "2.5 ALT", "3.5 ÜST", "KG VAR", "KG YOK",
"Sonraki gol EV ({h})", "Sonraki gol DEP ({a})", "Gol YOK (0.5 Alt)"

### 5. EN İYİ BAHIS
ŞIMDI_AL: [tek en iyi pazar] — [neden şu an ideal — max 15 kelime]
GEÇME: [kaçınılacak pazar] — [neden riskli — max 12 kelime]"""

# ══════════════════════════════════════════════════════════════════
# VERİ İŞLEME
# ══════════════════════════════════════════════════════════════════

def _calc_score_freq(score_pairs):
    from collections import Counter
    c = Counter(score_pairs)
    total = sum(c.values())
    return {f"{h}-{a}": {"count": cnt, "pct": round(cnt/total*100, 1)}
            for (h, a), cnt in sorted(c.items(), key=lambda x: -x[1])}

def parse_form(matches, tid):
    if not matches:
        return {}
    ms_r, ht_r = [], []
    gf, gc, htgf, htgc = [], [], [], []
    ht_ok_idx = []  # devre arası skoru GERÇEKTEN bilinen maçların sırası
    h_gf = h_gc = h_n = a_gf = a_gc = a_n = 0
    # recency-weighted accumulators (most recent match first in `matches`,
    # since api_team_matches() already sorts by utcDate desc)
    w_gf_sum = w_gc_sum = w_sum = 0.0
    w_h_gf_sum = w_h_gc_sum = w_h_sum = 0.0
    w_a_gf_sum = w_a_gc_sum = w_a_sum = 0.0
    RECENCY_DECAY = 0.90  # match i (0=most recent) gets weight 0.90**i

    for m in matches:
        if m.get("status") != "FINISHED":
            continue
 
        hid = m["homeTeam"]["id"]
 
        ft   = m.get("score", {}).get("fullTime") or {}
        fh   = ft.get("home") or 0
        fa   = ft.get("away") or 0
 
        ht_score = m.get("score", {}).get("halfTime") or {}
        # Sağlayıcı devre arası skorunu göndermediyse (None) bu 0-0 DEĞİLDİR; İY istatistiklerine katılmaz.
        ht_known = ht_score.get("home") is not None and ht_score.get("away") is not None
        hh = ht_score.get("home") or 0
        ha = ht_score.get("away") or 0
 
        fh = int(fh); fa = int(fa)
        hh = int(hh); ha = int(ha)
 
        if hid == tid:
            my_f, op_f, my_h, op_h = fh, fa, hh, ha
            h_gf += fh; h_gc += fa; h_n += 1
        else:
            my_f, op_f, my_h, op_h = fa, fh, ha, hh
            a_gf += fa; a_gc += fh; a_n += 1

        idx = len(ms_r)  # position before appending = recency rank
        w = RECENCY_DECAY ** idx
        w_gf_sum += my_f * w; w_gc_sum += op_f * w; w_sum += w
        if hid == tid:
            w_h_gf_sum += my_f * w; w_h_gc_sum += op_f * w; w_h_sum += w
        else:
            w_a_gf_sum += my_f * w; w_a_gc_sum += op_f * w; w_a_sum += w
 
        ms_r.append("G" if my_f > op_f else "B" if my_f == op_f else "M")
        gf.append(my_f);   gc.append(op_f)
        if ht_known:
            ht_r.append("G" if my_h > op_h else "B" if my_h == op_h else "M")
            htgf.append(my_h); htgc.append(op_h)
            ht_ok_idx.append(len(gf) - 1)
 
    n = len(ms_r)
    if n == 0:
        return {}
 
    pts5  = sum({"G": 3, "B": 1, "M": 0}[r] for r in ms_r[:5])
    gf_k = [gf[i] for i in ht_ok_idx]; gc_k = [gc[i] for i in ht_ok_idx]
    ht_n = len(htgf)
    tot_gf = sum(gf_k); tot_ht = sum(htgf)
    ht_pct = round(tot_ht / tot_gf * 100, 1) if tot_gf > 0 else 45.0
    st_gf  = [f - h for f, h in zip(gf_k, htgf)]
    st_gc  = [c - h for c, h in zip(gc_k, htgc)]
    sr = ms_r[0]; sn = 0
    for r in ms_r:
        if r == sr: sn += 1
        else: break

    # recency-weighted averages — recent matches count more than the 12th-oldest one
    w_avg_gf = round(w_gf_sum / w_sum, 3) if w_sum > 0 else round(sum(gf) / n, 3)
    w_avg_gc = round(w_gc_sum / w_sum, 3) if w_sum > 0 else round(sum(gc) / n, 3)
    w_h_avg_gf = round(w_h_gf_sum / w_h_sum, 3) if w_h_sum > 0 else None
    w_h_avg_gc = round(w_h_gc_sum / w_h_sum, 3) if w_h_sum > 0 else None
    w_a_avg_gf = round(w_a_gf_sum / w_a_sum, 3) if w_a_sum > 0 else None
    w_a_avg_gc = round(w_a_gc_sum / w_a_sum, 3) if w_a_sum > 0 else None

 
    return {
        "n": n,
        "form_list": ms_r[:8],
        "form_str":  "-".join(ms_r[:6]),
        "ht_form":   "-".join(ht_r[:5]),
        "pts5": pts5, "pts_pct": round(pts5 / 15 * 100, 1),
        "avg_gf":  round(sum(gf) / n, 2),    "avg_gc":  round(sum(gc) / n, 2),
        "w_avg_gf": w_avg_gf, "w_avg_gc": w_avg_gc,          # recency-weighted (recent maçlar daha ağır)
        "w_h_avg_gf": w_h_avg_gf, "w_h_avg_gc": w_h_avg_gc,  # recency-weighted, sadece iç saha maçları
        "w_a_avg_gf": w_a_avg_gf, "w_a_avg_gc": w_a_avg_gc,  # recency-weighted, sadece deplasman maçları
        "ht_n": ht_n,
        **({"ht_avg_gf": round(sum(htgf) / ht_n, 2), "ht_avg_gc": round(sum(htgc) / ht_n, 2),
            "st_avg_gf": round(sum(st_gf) / ht_n, 2), "st_avg_gc": round(sum(st_gc) / ht_n, 2)} if ht_n else {}),
        "ht_pct": ht_pct, "st_pct": round(100 - ht_pct, 1),
        "h_avg_gf": round(h_gf / h_n, 2) if h_n else 0,
        "h_avg_gc": round(h_gc / h_n, 2) if h_n else 0, "h_n": h_n,
        "a_avg_gf": round(a_gf / a_n, 2) if a_n else 0,
        "a_avg_gc": round(a_gc / a_n, 2) if a_n else 0, "a_n": a_n,
        "btts":  sum(1 for f, c in zip(gf, gc) if f > 0 and c > 0),
        "o15":   sum(1 for f, c in zip(gf, gc) if f + c > 1),
        "o25":   sum(1 for f, c in zip(gf, gc) if f + c > 2),
        "o35":   sum(1 for f, c in zip(gf, gc) if f + c > 3),
        "ht_o05": sum(1 for h, a in zip(htgf, htgc) if h + a > 0),
        "ht_o15": sum(1 for h, a in zip(htgf, htgc) if h + a > 1),
        "cs":    sum(1 for c in gc if c == 0),
        "fts":   sum(1 for f in gf if f == 0),
        "streak": f"{sn} {'galibiyet' if sr == 'G' else 'beraberlik' if sr == 'B' else 'mağlubiyet'} serisi",
        "ms_scores": [f"{f}-{c}" for f, c in zip(gf[:6], gc[:6])],
        "ht_scores": [f"{h}-{a}" for h, a in zip(htgf[:6], htgc[:6])],
        "ht_score_freq": _calc_score_freq(list(zip(htgf, htgc))),
        "ms_score_freq": _calc_score_freq(list(zip(gf, gc))),
    }

def parse_h2h(matches, home_id):
    if not matches:
        return {}
 
    hw = aw = dr = ht_hw = ht_aw = ht_dr = 0
    n_ht = 0
    rev21 = rev12 = revx1 = revx2 = btts = o25 = 0
    gl, ms_sc, ht_sc = [], [], []
 
    for m in matches:
        if m.get("status") != "FINISHED":
            continue
 
        hid = m["homeTeam"]["id"]
 
        ft = m.get("score", {}).get("fullTime") or {}
        fh = int(ft.get("home") or 0)
        fa = int(ft.get("away") or 0)
 
        ht_score = m.get("score", {}).get("halfTime") or {}
        ht_known = ht_score.get("home") is not None and ht_score.get("away") is not None
        hh = int(ht_score.get("home") or 0)
        ha = int(ht_score.get("away") or 0)
 
        if hid == home_id:
            my_f, op_f, my_h, op_h = fh, fa, hh, ha
        else:
            my_f, op_f, my_h, op_h = fa, fh, ha, hh
 
        if my_f > op_f:   hw += 1
        elif my_f < op_f: aw += 1
        else:             dr += 1
 
        if ht_known:
            n_ht += 1
            if my_h > op_h:   ht_hw += 1
            elif my_h < op_h: ht_aw += 1
            else:             ht_dr += 1
            if my_h < op_h and my_f > op_f: rev21 += 1
            if my_h > op_h and my_f < op_f: rev12 += 1
            if my_h == op_h and my_f > op_f: revx1 += 1
            if my_h == op_h and my_f < op_f: revx2 += 1
 
        if my_f > 0 and op_f > 0: btts += 1
        if my_f + op_f > 2:       o25  += 1
 
        gl.append(my_f + op_f)
        ms_sc.append(f"{my_f}-{op_f}")
        if ht_known:
            ht_sc.append(f"{my_h}-{op_h}")
 
    n = len(gl)
    if n == 0:
        return {}
 
    p = lambda x: round(x / n * 100, 1)
    ph = lambda x: round(x / n_ht * 100, 1) if n_ht else 0
    return {
        "n": n, "n_ht": n_ht, "hw": hw, "dr": dr, "aw": aw,
        "hw_pct": p(hw), "dr_pct": p(dr), "aw_pct": p(aw),
        "ht_hw": ht_hw, "ht_dr": ht_dr, "ht_aw": ht_aw,
        "ht_hw_pct": ph(ht_hw), "ht_dr_pct": ph(ht_dr), "ht_aw_pct": ph(ht_aw),
        "rev21": rev21, "rev21_pct": ph(rev21),
        "rev12": rev12, "rev12_pct": ph(rev12),
        "revx1": revx1, "revx1_pct": ph(revx1),
        "revx2": revx2, "revx2_pct": ph(revx2),
        "avg_goals": round(sum(gl) / n, 2) if n else 0,
        "o25": o25, "o25_pct": p(o25),
        "btts": btts, "btts_pct": p(btts),
        "ms_scores": ms_sc, "ht_scores": ht_sc,
    }

# ══════════════════════════════════════════════════════════════════
# POISSON
# ══════════════════════════════════════════════════════════════════

def poi(lam, k):
    """Poisson PMF with input validation; does not fabricate a fallback rate."""
    try:
        lam = float(lam)
        k = int(k)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(lam) or lam < 0 or k < 0:
        return 0.0
    lam = max(lam, 1e-9)
    try:
        return math.exp(-lam) * (lam ** k) / math.factorial(k)
    except (OverflowError, ValueError):
        return 0.0


def calc_xg(tf, of, is_home):
    """Estimate a team's expected goals from available team and opponent form.

    Missing data returns None instead of a generic fixed xG. Venue-specific
    form, recency-weighted output and the opponent's goals-conceded rate are
    combined with weights that depend on the local sample size.
    """
    if not tf or not of or tf.get("n", 0) <= 0 or of.get("n", 0) <= 0:
        return None

    league_anchor = 1.30
    w_gf = tf.get("w_avg_gf", tf.get("avg_gf"))
    if w_gf is None:
        return None

    if is_home:
        loc = tf.get("w_h_avg_gf")
        if loc is None:
            loc = tf.get("h_avg_gf")
        loc_n = tf.get("h_n", 0)
    else:
        loc = tf.get("w_a_avg_gf")
        if loc is None:
            loc = tf.get("a_avg_gf")
        loc_n = tf.get("a_n", 0)
    if loc is None or loc_n <= 0:
        loc = w_gf

    opp_gc = of.get("w_avg_gc", of.get("avg_gc"))
    if opp_gc is None:
        return None

    loc_weight = min(0.60, 0.20 + max(0, loc_n) * 0.08)
    gen_weight = 0.35
    opp_weight = 0.45
    anchor_weight = 0.15 if min(tf.get("n", 0), of.get("n", 0)) < 5 else 0.0
    total_w = loc_weight + gen_weight + opp_weight + anchor_weight
    xg = (float(loc) * loc_weight + float(w_gf) * gen_weight
          + float(opp_gc) * opp_weight + league_anchor * anchor_weight) / total_w
    if not math.isfinite(xg):
        return None
    return round(max(0.25, min(4.5, xg)), 3)


HT_GOAL_SHARE = 0.44  # Büyük liglerde gerçek maçlarda ilk yarı gol payı ≈ %44-45


def calc_ht_xg(team_form, opponent_form, xg):
    """İlk yarı xG: gerçek İY gol verisi (yalnızca devre arası skoru bilinen maçlar) + lig geneli İY payı.

    Devre arası verisi yoksa İY xG, maç xG'sinin lig geneli payı (%44) olarak alınır;
    eksik veri 0 gol gibi okunmaz ve İY skor olasılıklarını çökertmez.
    """
    if not team_form or not opponent_form or xg is None:
        return None
    try:
        full_xg = float(xg)
        baseline = full_xg * HT_GOAL_SHARE
        ht_for = team_form.get("ht_avg_gf")
        ht_against = opponent_form.get("ht_avg_gc")
        n_team = int(team_form.get("ht_n", 0) or 0)
        n_opp = int(opponent_form.get("ht_n", 0) or 0)
        if ht_for is None or ht_against is None or n_team <= 0 or n_opp <= 0:
            estimate = baseline
        else:
            empirical = (float(ht_for) + float(ht_against)) / 2.0
            n_eff = min(n_team, n_opp)
            blend_w = min(0.70, n_eff / (n_eff + 6.0))
            estimate = empirical * blend_w + baseline * (1.0 - blend_w)
        estimate = max(0.05, min(estimate, full_xg * 0.65))
        return round(estimate, 3)
    except (TypeError, ValueError, OverflowError):
        return None


def _score_grid_limit(*lambdas):
    valid = [max(0.0, float(x)) for x in lambdas if x is not None and math.isfinite(float(x))]
    peak = max(valid, default=1.5)
    # Include high-score tails, while placing a practical bound on computation.
    return max(8, min(14, int(math.ceil(peak + 7 * math.sqrt(max(peak, 0.01)) + 2))))


def _poisson_1d(lam, mx):
    vals = [poi(lam, k) for k in range(mx + 1)]
    coverage = sum(vals)
    if coverage <= 0:
        return [1.0] + [0.0] * mx, 0.0
    return [v / coverage for v in vals], min(1.0, coverage)


def score_mat(hx, ax, mx=None):
    """Scoreline probabilities in percent across a sufficiently wide score grid.

    If mx is omitted, the grid adapts to the xG inputs (minimum 0..8,
    maximum 0..14). Probabilities are normalized over the displayed grid;
    the joint model separately reports the theoretical coverage of that grid.
    """
    try:
        hx, ax = float(hx), float(ax)
    except (TypeError, ValueError, OverflowError):
        return {}
    if not math.isfinite(hx) or not math.isfinite(ax) or hx < 0 or ax < 0:
        return {}
    if mx is None:
        mx = _score_grid_limit(hx, ax)
    mx = max(0, int(mx))
    hp, _ = _poisson_1d(hx, mx)
    ap, _ = _poisson_1d(ax, mx)
    grid = {(h, a): hp[h] * ap[a] * 100.0
            for h in range(mx + 1) for a in range(mx + 1)}
    total = sum(grid.values())
    if total > 0:
        grid = {k: v * 100.0 / total for k, v in grid.items()}
    return {k: round(v, 6) for k, v in grid.items()}


def compute_joint_score_model(hx, ax, h_htxg, a_htxg, adjust=None):
    """Build a coherent HT → second-half → FT model and exact IY/MS outcomes.

    Half-time score and second-half goals are modeled separately. Full-time
    scores are the sum of those two states, so a team cannot lose goals after
    half-time. Return probabilities for all 9 IY/MS combinations, including
    exact 1/2 and 2/1 comeback probabilities, not products of independent
    first-half and full-time marginals.
    """
    try:
        hx, ax = float(hx), float(ax)
        h_htxg, a_htxg = float(h_htxg), float(a_htxg)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(v) and v >= 0 for v in (hx, ax, h_htxg, a_htxg)):
        return None

    # Keep the half-time rates compatible with the full-match goal budget.
    # This preserves the final xG while preventing an impossible negative 2H rate.
    h_htxg = min(max(h_htxg, 0.001), max(0.001, hx * 0.65))
    a_htxg = min(max(a_htxg, 0.001), max(0.001, ax * 0.65))
    h_2hxg = max(0.001, hx - h_htxg)
    a_2hxg = max(0.001, ax - a_htxg)
    mx = _score_grid_limit(hx, ax, h_htxg, a_htxg, h_2hxg, a_2hxg)

    ht_mat = score_mat(h_htxg, a_htxg, mx)
    sh_mat = score_mat(h_2hxg, a_2hxg, mx)
    adjust = adjust or {}
    if adjust.get("ht"):  # geçmiş maçlarla düzeltilen ilk yarı skorları
        ht_mat = {k: v * adjust["ht"].get(k, 1.0) for k, v in ht_mat.items()}
        _t = sum(ht_mat.values())
        ht_mat = {k: round(v * 100.0 / _t, 6) for k, v in ht_mat.items()}
    # ikinci yarı temposu devre arası duruma göre değişir (geride olan yüklenir)
    _state = adjust.get("state") or {}
    sh_by = {r: score_mat(h_2hxg * _state[r][0], a_2hxg * _state[r][1], mx) if r in _state else sh_mat for r in ("1", "X", "2")}
    _combo_f = adjust.get("combo") or {}
    ms_accum = {}
    kg_accum = {"VV": 0.0, "VY": 0.0, "YV": 0.0, "YY": 0.0}
    combo_accum = {f"{iy}/{ms}": 0.0 for iy in ("1", "X", "2") for ms in ("1", "X", "2")}

    def _result(hg, ag):
        return "1" if hg > ag else ("2" if hg < ag else "X")

    for (hh, ha), p_ht in ht_mat.items():
        iy_result = _result(hh, ha)
        for (sh, sa), p_sh in sh_by[iy_result].items():
            final_h, final_a = hh + sh, ha + sa
            p_joint = p_ht * p_sh / 100.0 * _combo_f.get(f"{iy_result}/{_result(final_h, final_a)}", 1.0)
            key = (final_h, final_a)
            ms_accum[key] = ms_accum.get(key, 0.0) + p_joint
            combo_accum[f"{iy_result}/{_result(final_h, final_a)}"] += p_joint
            _iy_kg = hh > 0 and ha > 0
            _ms_kg = final_h > 0 and final_a > 0
            kg_accum[("V" if _iy_kg else "Y") + ("V" if _ms_kg else "Y")] += p_joint

    total_ms = sum(ms_accum.values())
    if total_ms > 0:
        ms_mat = {k: round(v * 100.0 / total_ms, 6) for k, v in ms_accum.items()}
    else:
        ms_mat = {}
    total_combo = sum(combo_accum.values())
    if total_combo > 0:
        combo_accum = {k: v * 100.0 / total_combo for k, v in combo_accum.items()}
    combo_accum = {k: round(v, 6) for k, v in combo_accum.items()}

    _tkg = sum(kg_accum.values())
    kg_combo = {k: round(v * 100.0 / _tkg, 6) for k, v in kg_accum.items()} if _tkg > 0 else {}
    _, ht_h_cov = _poisson_1d(h_htxg, mx)
    _, ht_a_cov = _poisson_1d(a_htxg, mx)
    _, sh_h_cov = _poisson_1d(h_2hxg, mx)
    _, sh_a_cov = _poisson_1d(a_2hxg, mx)
    coverage = ht_h_cov * ht_a_cov * sh_h_cov * sh_a_cov * 100.0

    return {
        "ms_mat": ms_mat,
        "ht_mat": ht_mat,
        "second_half_mat": sh_mat,
        "combos": combo_accum,
        "kg_combo": kg_combo,
        "rev21": combo_accum.get("2/1", 0.0),
        "rev12": combo_accum.get("1/2", 0.0),
        "ht_xg_home": round(h_htxg, 3),
        "ht_xg_away": round(a_htxg, 3),
        "second_half_xg_home": round(h_2hxg, 3),
        "second_half_xg_away": round(a_2hxg, 3),
        "coverage_pct": round(coverage, 4),
        "max_goals_per_half": mx,
    }


def compute_stats(ms_mat, ht_mat, joint_model=None):
    if not ms_mat or not ht_mat:
        return {"model_available": False, "coverage_pct": 0.0}

    def _sum_pct(mat, pred):
        return sum(v for (h, a), v in mat.items() if pred(h, a))

    p1 = _sum_pct(ms_mat, lambda h, a: h > a)
    px = _sum_pct(ms_mat, lambda h, a: h == a)
    p2 = _sum_pct(ms_mat, lambda h, a: h < a)
    iy1 = _sum_pct(ht_mat, lambda h, a: h > a)
    iyx = _sum_pct(ht_mat, lambda h, a: h == a)
    iy2 = _sum_pct(ht_mat, lambda h, a: h < a)

    if joint_model and joint_model.get("combos"):
        combos_dict = dict(joint_model["combos"])
    else:
        # Compatibility only; normal app flow always supplies joint_model.
        combos_dict = {}
        for iy, ip in (("1", iy1), ("X", iyx), ("2", iy2)):
            for ms, mp in (("1", p1), ("X", px), ("2", p2)):
                combos_dict[f"{iy}/{ms}"] = ip * mp / 100.0
    combos = sorted(((k, round(v, 2)) for k, v in combos_dict.items()), key=lambda x: -x[1])

    u15 = _sum_pct(ms_mat, lambda h, a: h + a > 1)
    u25 = _sum_pct(ms_mat, lambda h, a: h + a > 2)
    u35 = _sum_pct(ms_mat, lambda h, a: h + a > 3)
    u45 = _sum_pct(ms_mat, lambda h, a: h + a >= 5)
    u6 = _sum_pct(ms_mat, lambda h, a: h + a >= 6)
    kg = _sum_pct(ms_mat, lambda h, a: h > 0 and a > 0)
    # İY KG VAR yalnızca İLK YARI skor matrisinden; MS KG VAR yalnızca MAÇ SONU matrisinden.
    ht_kg = _sum_pct(ht_mat, lambda h, a: h > 0 and a > 0)
    _kgc = (joint_model or {}).get("kg_combo") or {}
    if _kgc:
        kg_vv, kg_vy, kg_yv, kg_yy = (_kgc.get("VV", 0.0), _kgc.get("VY", 0.0), _kgc.get("YV", 0.0), _kgc.get("YY", 0.0))
    else:  # İY KG VAR ⇒ MS KG VAR olduğundan tablo tekil olasılıklardan da türetilebilir
        kg_vv, kg_vy, kg_yv, kg_yy = ht_kg, 0.0, max(0.0, kg - ht_kg), max(0.0, 100.0 - kg)
    ht_o05 = _sum_pct(ht_mat, lambda h, a: h + a > 0)
    ht_o15 = _sum_pct(ht_mat, lambda h, a: h + a > 1)
    ht_o25 = _sum_pct(ht_mat, lambda h, a: h + a > 2)
    return {
        "model_available": True,
        "p1": round(p1, 2), "px": round(px, 2), "p2": round(p2, 2),
        "iy1": round(iy1, 2), "iyx": round(iyx, 2), "iy2": round(iy2, 2),
        "combos": combos,
        "u15": round(u15, 2), "alt15": round(max(0.0, 100 - u15), 2),
        "u25": round(u25, 2), "alt25": round(max(0.0, 100 - u25), 2),
        "u35": round(u35, 2), "alt35": round(max(0.0, 100 - u35), 2),
        "u45": round(u45, 2), "alt45": round(max(0.0, 100 - u45), 2),
        "u6": round(u6, 2),
        "ht_o05": round(ht_o05, 2), "ht_u05": round(max(0.0, 100 - ht_o05), 2),
        "ht_o15": round(ht_o15, 2), "ht_u15": round(max(0.0, 100 - ht_o15), 2),
        "ht_o25": round(ht_o25, 2), "ht_u25": round(max(0.0, 100 - ht_o25), 2),
        "kg": round(kg, 2), "kgy": round(max(0.0, 100 - kg), 2),
        "ms_kg": round(kg, 2), "ms_kgy": round(max(0.0, 100 - kg), 2),
        "ht_kg": round(ht_kg, 2), "ht_kgy": round(max(0.0, 100 - ht_kg), 2),
        "kg_vv": round(kg_vv, 2), "kg_vy": round(kg_vy, 2), "kg_yv": round(kg_yv, 2), "kg_yy": round(kg_yy, 2),
        "rev21": round(joint_model.get("rev21", combos_dict.get("2/1", 0.0)), 3) if joint_model else round(combos_dict.get("2/1", 0.0), 3),
        "rev12": round(joint_model.get("rev12", combos_dict.get("1/2", 0.0)), 3) if joint_model else round(combos_dict.get("1/2", 0.0), 3),
        "coverage_pct": joint_model.get("coverage_pct", 100.0) if joint_model else 100.0,
    }


# ══════════════════════════════════════════════════════════════════
# ODDS MODÜLÜ
# ══════════════════════════════════════════════════════════════════

FDCOUK_FIXTURE_URL = "https://www.football-data.co.uk/fixtures.csv"

FD_ORG_TO_COUK = {
    "PL":"E0","ELC":"E1","PD":"SP1","BL1":"D1",
    "SA":"I1","FL1":"F1","DED":"N1","PPL":"P1",
}

FD_ORG_TO_ODDSAPI = {
    "PL":  "soccer_epl",
    "ELC": "soccer_efl_champ",
    "PD":  "soccer_spain_la_liga",
    "BL1": "soccer_germany_bundesliga",
    "SA":  "soccer_italy_serie_a",
    "FL1": "soccer_france_ligue_one",
    "DED": "soccer_netherlands_eredivisie",
    "PPL": "soccer_portugal_primeira_liga",
    "CL":  "soccer_uefa_champs_league",
    "EL":  "soccer_uefa_europa_league",
    "ECL": "soccer_uefa_europa_conference_league",
    "BSA": "soccer_brazil_campeonato",
}

ODDS_API_KEY = ODDS_API_KEY_DEFAULT

_SEASON_START = date.today().year if date.today().month >= 7 else date.today().year - 1
SEASON_CODES = [f"{(_SEASON_START - i) % 100:02d}{(_SEASON_START - i + 1) % 100:02d}" for i in range(6)]

@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fixtures_with_odds(couk_code):
    import io, csv as _csv

    def fetch_text(url):
        try:
            r = requests.get(url, timeout=15)
            if r.status_code != 200:
                return []
            try:    txt = r.content.decode("utf-8")
            except: txt = r.content.decode("latin-1")
            rows = list(_csv.DictReader(io.StringIO(txt)))
            return [row for row in rows if any(v.strip() for v in row.values())]
        except:
            return []

    def extract_odds(rows, require_div=None):
        out = {}
        for row in rows:
            if require_div and row.get("Div","").strip() != require_div:
                continue
            home = row.get("HomeTeam","").strip()
            away = row.get("AwayTeam","").strip()
            if not home or not away:
                continue
            fthg = row.get("FTHG","").strip()
            if fthg not in ("","?","-"):
                continue
            def pick(*keys):
                for k in keys:
                    v = _safe_float(row.get(k,""))
                    if v and v > 1.0: return v
                return None
            o1  = pick("B365H","AvgH","PSH","IWH","VCH","WHH")
            ox  = pick("B365D","AvgD","PSD","IWD","VCD","WHD")
            o2  = pick("B365A","AvgA","PSA","IWA","VCA","WHA")
            if not (o1 and ox and o2):
                continue
            o25 = pick("B365>2.5","Avg>2.5","P>2.5")
            u25 = pick("B365<2.5","Avg<2.5","P<2.5")
            src = "Bet365" if row.get("B365H","").strip() else "football-data.co.uk"
            out[f"{home}|||{away}"] = {
                "home":home,"away":away,
                "o1":o1,"ox":ox,"o2":o2,
                "o25_ov":o25,"o25_un":u25,
                "source": f"football-data.co.uk ({src})"
            }
        return out

    rows = fetch_text(FDCOUK_FIXTURE_URL)
    result = extract_odds(rows, require_div=couk_code)
    if result:
        return result

    for season in SEASON_CODES[:2]:
        url = f"https://www.football-data.co.uk/mmz4281/{season}/{couk_code}.csv"
        rows = fetch_text(url)
        if rows:
            r2 = extract_odds(rows, require_div=None)
            if r2:
                return r2

    return {}

AF_BASE   = "https://v3.football.api-sports.io"

FD_TO_AF_LEAGUE = {
    "PL": 39, "ELC": 40, "FAC": 45,
    "PD": 140, "BL1": 78, "SA": 135,
    "FL1": 61, "DED": 88, "PPL": 94,
    "CL": 2, "EL": 3, "ECL": 848,
    "BSA": 71,
}

@st.cache_data(ttl=3600, show_spinner=False)
def af_get(endpoint, params, key):
    if not key or _af_is_suspended(key):
        return []
    try:
        r = requests.get(
            f"{AF_BASE}/{endpoint}",
            headers={"x-apisports-key": key},
            params=params, timeout=15
        )
        if r.status_code == 200:
            data = r.json()
            if _af_payload_is_suspended(data):
                _af_mark_suspended(key)
                return []
            if isinstance(data, dict) and data.get("errors"):
                _record_provider_diagnostic("API-Football oran/istatistik", "API hatası", str(data.get("errors"))[:180])
                return []
            if debug:
                rem = r.headers.get("X-RateLimit-Remaining","?")
                st.caption(f"🐛 AF /{endpoint} → {r.status_code} | Kalan istek: {rem}")
            return data.get("response", [])
        if r.status_code == 401:
            st.warning("⚠️ API-Football key geçersiz — dashboard.api-football.com'dan kontrol edin")
        elif r.status_code == 499:
            st.warning("⚠️ API-Football günlük limit doldu (100 istek/gün)")
        if debug:
            st.caption(f"🐛 AF /{endpoint} → HTTP {r.status_code}")
        return []
    except Exception as e:
        if debug: st.caption(f"🐛 AF error: {e}")
        return []

def get_af_fixture_id(af_key, league_id, match_date, home_name, away_name):
    year = int(match_date[:4])
    month = int(match_date[5:7])
    season_year = year if month >= 7 else year - 1

    fixtures = af_get("fixtures", {
        "league": league_id,
        "date":   match_date,
        "season": season_year,
    }, af_key)

    if debug:
        st.caption(f"🐛 AF fixtures league={league_id} date={match_date} season={season_year} → {len(fixtures)} maç")
        for fx in fixtures[:3]:
            h_n = fx.get("teams",{}).get("home",{}).get("name","?")
            a_n = fx.get("teams",{}).get("away",{}).get("name","?")
            st.caption(f"🐛   {h_n} vs {a_n}")

    for f in fixtures:
        h = f.get("teams",{}).get("home",{}).get("name","")
        a = f.get("teams",{}).get("away",{}).get("name","")
        if fuzzy_match_team(h, home_name) and fuzzy_match_team(a, away_name):
            return f.get("fixture",{}).get("id")
    return None

def get_af_odds(af_key, fixture_id):
    odds_data = af_get("odds", {"fixture": fixture_id}, af_key)

    if debug:
        st.caption(f"🐛 AF /odds fixture={fixture_id} → {len(odds_data)} item")

    def parse_bookmaker(bm):
        o1 = ox = o2 = o25_ov = o25_un = None
        for bet in bm.get("bets", []):
            bet_name = bet.get("name", "").lower()
            bet_id   = bet.get("id", 0)
            if (bet_id == 1 or "match winner" in bet_name) and o1 is None:
                for v in bet.get("values", []):
                    val = v.get("value", "")
                    odd = _safe_float(v.get("odd"))
                    if val in ("Home", "1"):    o1 = odd
                    elif val in ("Draw", "X"):  ox = odd
                    elif val in ("Away", "2"):  o2 = odd
            if (bet_id == 5 or "goals over/under" in bet_name) and o25_ov is None:
                for v in bet.get("values", []):
                    val = v.get("value", "")
                    odd = _safe_float(v.get("odd"))
                    if "over" in val.lower() and "2.5" in val:  o25_ov = odd
                    elif "under" in val.lower() and "2.5" in val: o25_un = odd
        return o1, ox, o2, o25_ov, o25_un

    best_o1 = best_ox = best_o2 = best_o25_ov = best_o25_un = None
    best_source = "api-football.com"

    for item in odds_data:
        bookmakers = item.get("bookmakers", [])

        bet365_bm = next((bm for bm in bookmakers
                          if "bet365" in bm.get("name","").lower()), None)
        if bet365_bm:
            o1, ox, o2, o25_ov, o25_un = parse_bookmaker(bet365_bm)
            if o1 and ox and o2:
                best_o1, best_ox, best_o2 = o1, ox, o2
                best_o25_ov, best_o25_un = o25_ov, o25_un
                best_source = "Bet365"
                if debug: st.caption(f"🐛 Bet365 oranı bulundu: 1={o1} X={ox} 2={o2}")
                break

        if not best_o1:
            for bm in bookmakers:
                o1, ox, o2, o25_ov, o25_un = parse_bookmaker(bm)
                if o1 and ox and o2:
                    best_o1, best_ox, best_o2 = o1, ox, o2
                    best_o25_ov, best_o25_un = o25_ov, o25_un
                    best_source = bm.get("name", "api-football.com")
                    if debug: st.caption(f"🐛 [{best_source}] oranı bulundu: 1={o1} X={ox} 2={o2}")
                    break

        if best_o1:
            break

    if not (best_o1 and best_ox and best_o2):
        if debug: st.caption(f"🐛 AF odds bulunamadı fixture_id={fixture_id}")
        return None

    return {
        "o1": round(best_o1,2), "ox": round(best_ox,2), "o2": round(best_o2,2),
        "o25_ov": round(best_o25_ov,2) if best_o25_ov else None,
        "o25_un": round(best_o25_un,2) if best_o25_un else None,
        "source": best_source
    }

def get_match_odds(sel_code, odds_api_key, hn, an, auto_odds,
                   match_date=None, af_key=None, league_name=None, country_name=None, couk_code=None):
    if not auto_odds:
        return None

    if odds_api_key and odds_api_key.strip():
        result = get_odds_api_odds(odds_api_key, sel_code, hn, an, match_date,
                                    sport_key_override=_oddsapi_sport_for_competition(league_name, country_name))
        if result:
            return result

    if af_key and af_key.strip():
        af_league = FD_TO_AF_LEAGUE.get(sel_code)
        if af_league and match_date:
            cache_fid = f"af_fid_{sel_code}_{match_date}_{hn[:6]}"
            if cache_fid not in st.session_state:
                fid = get_af_fixture_id(af_key, af_league, match_date, hn, an)
                st.session_state[cache_fid] = fid
            else:
                fid = st.session_state[cache_fid]
            if debug: st.caption(f"🐛 AF fixture_id={fid} | {hn} vs {an}")
            if fid:
                cache_odds = f"af_odds_{fid}"
                if cache_odds not in st.session_state:
                    result = get_af_odds(af_key, fid)
                    st.session_state[cache_odds] = result
                else:
                    result = st.session_state[cache_odds]
                if result:
                    return result

    couk_code = couk_code or FD_ORG_TO_COUK.get(sel_code)
    if couk_code:
        fo_key = f"fdcouk_{couk_code}"
        if fo_key not in st.session_state:
            fo = fetch_fixtures_with_odds(couk_code)
            st.session_state[fo_key] = fo
        else:
            fo = st.session_state[fo_key]
        if debug:
            st.caption(f"🐛 fdcouk [{couk_code}] {len(fo)} maç bulundu")
        result = match_odds_to_fixture(fo, hn, an)
        if result:
            return result

    if match_date:
        result = get_sofascore_odds(hn, an, match_date)
        if result:
            return result

    return None

ODDS_API_BASE = "https://api.the-odds-api.com/v4"

FD_TO_ODDSAPI_SPORT = {
    "PL":  "soccer_epl",
    "ELC": "soccer_efl_champ",
    "PD":  "soccer_spain_la_liga",
    "BL1": "soccer_germany_bundesliga",
    "SA":  "soccer_italy_serie_a",
    "FL1": "soccer_france_ligue_one",
    "DED": "soccer_netherlands_eredivisie",
    "PPL": "soccer_portugal_primeira_liga",
    "CL":  "soccer_uefa_champs_league",
    "EL":  "soccer_uefa_europa_league",
    "ECL": "soccer_uefa_europa_conference_league",
    "BSA": "soccer_brazil_campeonato",
}

# Sport keys documented by The Odds API for the requested competitions.
_ODDS_API_CURATED_SPORTS = {
    "uefa_el":"soccer_uefa_europa_league", "pt_primeira":"soccer_portugal_primeira_liga",
    "se_allsvenskan":"soccer_sweden_allsvenskan", "se_superettan":"soccer_sweden_superettan",
    "tr_superlig":"soccer_turkey_super_league",
    "eng_premier":"soccer_epl", "eng_championship":"soccer_efl_champ",
    "eng_leagueone":"soccer_england_league1", "eng_leaguetwo":"soccer_england_league2",
    "uefa_cl":"soccer_uefa_champs_league",
    "uefa_ecl":"soccer_uefa_europa_conference_league",
    "fr_ligue1":"soccer_france_ligue_one", "fr_ligue2":"soccer_france_ligue_two",
    "es_laliga":"soccer_spain_la_liga", "es_laliga2":"soccer_spain_segunda_division",
    "it_seriea":"soccer_italy_serie_a", "it_serieb":"soccer_italy_serie_b",
    "de_bundesliga":"soccer_germany_bundesliga", "de_bundesliga2":"soccer_germany_bundesliga2",
    "de_3liga":"soccer_germany_liga3",
    "nl_eredivisie":"soccer_netherlands_eredivisie",
    "be_proleague":"soccer_belgium_first_div",
    "sco_premiership":"soccer_spl", "at_bundesliga":"soccer_austria_bundesliga",
    "dk_superliga":"soccer_denmark_superliga", "ch_superleague":"soccer_switzerland_superleague",
    "no_eliteserien":"soccer_norway_eliteserien", "pl_ekstraklasa":"soccer_poland_ekstraklasa",
    "gr_superleague":"soccer_greece_super_league", "ru_premier":"soccer_russia_premier_league",
    "au_aleague":"soccer_australia_aleague", "jp_j1":"soccer_japan_j_league",
    "kr_kleague1":"soccer_korea_kleague1", "cn_superleague":"soccer_china_superleague",
}

def _oddsapi_sport_for_competition(league_name, country_name=""):
    spec = _curated_spec_for_league(league_name, country_name)
    return _ODDS_API_CURATED_SPORTS.get(spec["key"]) if spec else None

@st.cache_data(ttl=60, show_spinner=False)
def fetch_live_odds_api(api_key, sport_key):
    try:
        r = requests.get(
            f"{ODDS_API_BASE}/sports/{sport_key}/odds/",
            params={"apiKey":api_key,"regions":"eu","markets":"h2h,totals",
                    "oddsFormat":"decimal","bookmakers":"bet365,pinnacle,unibet,williamhill"},
            timeout=15)
        return r.json() if r.status_code == 200 else []
    except:
        return []

def get_live_match_odds(api_key, sport_key, hn, an):
    if not api_key or not sport_key:
        return None
    ck = f"liveodds_{sport_key}_{hn[:5]}"
    if ck not in st.session_state:
        st.session_state[ck] = fetch_live_odds_api(api_key, sport_key)
    data = st.session_state.get(ck, [])
    for game in data:
        if not (fuzzy_match_team(game.get("home_team",""), hn) and
                fuzzy_match_team(game.get("away_team",""), an)):
            continue
        bms = game.get("bookmakers", [])
        bm = next((b for b in bms if "bet365" in b.get("key","")), None) or \
             next((b for b in bms if "pinnacle" in b.get("key","")), None) or \
             (bms[0] if bms else None)
        if not bm:
            continue
        res = {"h2h":{}, "totals":{}, "source": bm.get("title","?")}
        for mkt in bm.get("markets",[]):
            if mkt.get("key") == "h2h":
                for oc in mkt.get("outcomes",[]):
                    p = _safe_float(oc.get("price"))
                    n = oc.get("name","")
                    if n == game["home_team"]: res["h2h"]["1"] = round(p,2)
                    elif n == game["away_team"]: res["h2h"]["2"] = round(p,2)
                    else: res["h2h"]["X"] = round(p,2)
            elif mkt.get("key") == "totals":
                for oc in mkt.get("outcomes",[]):
                    pt = _safe_float(oc.get("point"))
                    pr = _safe_float(oc.get("price"))
                    if not pt or not pr: continue
                    dr = "over" if "over" in oc.get("name","").lower() else "under"
                    res["totals"][f"{pt}_{dr}"] = round(pr,2)
        if res["h2h"] or res["totals"]:
            return res
    return None

@st.cache_data(ttl=1800, show_spinner=False)
def fetch_odds_api(api_key, sport_key):
    try:
        r = requests.get(
            f"{ODDS_API_BASE}/sports/{sport_key}/odds/",
            params={
                "apiKey":    api_key,
                "regions":   "eu",
                "markets":   "h2h,totals",
                "oddsFormat":"decimal",
                "bookmakers":"bet365,pinnacle,unibet,williamhill,betfair",
            },
            timeout=15
        )
        if r.status_code == 200:
            remaining = r.headers.get("x-requests-remaining","?")
            if debug: st.caption(f"🐛 OddsAPI {sport_key} → {len(r.json())} maç | Kalan: {remaining}")
            return r.json()
        elif r.status_code == 401:
            st.warning("⚠️ The Odds API key geçersiz — the-odds-api.com'dan kontrol edin")
        elif r.status_code == 422:
            st.warning(f"⚠️ The Odds API: bu lig desteklenmiyor ({sport_key})")
        if debug: st.caption(f"🐛 OddsAPI HTTP {r.status_code}: {r.text[:100]}")
        return []
    except Exception as e:
        if debug: st.caption(f"🐛 OddsAPI error: {e}")
        return []

def _odds_consensus_from_books(book_prob_rows):
    """Average overround-removed market probabilities across independent books."""
    if not book_prob_rows:
        return None
    keys = ("p1", "px", "p2")
    out = {}
    for key in keys:
        vals = [float(row[key]) for row in book_prob_rows if key in row and row[key] is not None]
        if not vals:
            return None
        out[key] = round(sum(vals) / len(vals), 2)
    total = sum(out[k] for k in keys)
    if total <= 0:
        return None
    for key in keys:
        out[key] = round(out[key] * 100.0 / total, 2)
    out["vig"] = round(sum(float(row.get("vig", 0) or 0) for row in book_prob_rows) / len(book_prob_rows), 2)
    out["books"] = len(book_prob_rows)
    return out


def get_odds_api_odds(api_key, sel_code, hn, an, match_date, sport_key_override=None):
    """Return best available 1X2/totals prices plus a separate multi-book consensus.

    Prices are best-of-listed-bookmakers; the consensus probability is calculated
    separately from each bookmaker's own margin-removed 1X2 market. They must not
    be confused: best price is for EV evaluation, consensus is the market baseline.
    """
    sport_key = sport_key_override or FD_TO_ODDSAPI_SPORT.get(sel_code)
    if not sport_key:
        return None

    cache_key = f"oddsapi_{sport_key}_{match_date or 'any'}"
    if cache_key not in st.session_state:
        data = fetch_odds_api(api_key, sport_key)
        st.session_state[cache_key] = data
    else:
        data = st.session_state[cache_key]
    if not data:
        return None

    import datetime as _dt
    target_date = None
    if match_date:
        try:
            target_date = _dt.datetime.strptime(match_date, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            pass

    for game in data:
        gdate = game.get("commence_time", "")[:10]
        if target_date:
            try:
                gd = _dt.datetime.strptime(gdate, "%Y-%m-%d").date()
                if abs((gd - target_date).days) > 1:
                    continue
            except (TypeError, ValueError):
                continue
        g_home, g_away = game.get("home_team", ""), game.get("away_team", "")
        if not (fuzzy_match_team(g_home, hn) and fuzzy_match_team(g_away, an)):
            continue

        best = {"1": (None, None), "X": (None, None), "2": (None, None)}
        best_totals = {"over": (None, None), "under": (None, None)}
        consensus_rows = []
        bookmakers = game.get("bookmakers", []) or []
        for bm in bookmakers:
            one_x_two = {}
            totals = {"over": None, "under": None}
            for market in bm.get("markets", []) or []:
                key = market.get("key")
                for outcome in market.get("outcomes", []) or []:
                    price = _safe_float(outcome.get("price"))
                    if price is None or price <= 1.0:
                        continue
                    name = str(outcome.get("name", "")).strip()
                    if key in ("h2h", "h2h_3_way"):
                        if name == g_home:
                            one_x_two["1"] = price
                        elif name == g_away:
                            one_x_two["2"] = price
                        else:
                            one_x_two["X"] = price
                    elif key == "totals":
                        point = _safe_float(outcome.get("point"))
                        if point is not None and abs(point - 2.5) < 1e-6:
                            side = "over" if "over" in name.lower() else "under" if "under" in name.lower() else None
                            if side:
                                totals[side] = price
            if all(one_x_two.get(k) and one_x_two[k] > 1 for k in ("1", "X", "2")):
                inv = {k: 1.0 / one_x_two[k] for k in ("1", "X", "2")}
                sm = sum(inv.values())
                if sm > 0:
                    consensus_rows.append({"p1": inv["1"] / sm * 100,
                                           "px": inv["X"] / sm * 100,
                                           "p2": inv["2"] / sm * 100,
                                           "vig": (sum(inv.values()) - 1) * 100})
                for key in ("1", "X", "2"):
                    if best[key][0] is None or one_x_two[key] > best[key][0]:
                        best[key] = (one_x_two[key], bm.get("title", bm.get("key", "?")))
            for side in ("over", "under"):
                if totals[side] and (best_totals[side][0] is None or totals[side] > best_totals[side][0]):
                    best_totals[side] = (totals[side], bm.get("title", bm.get("key", "?")))

        if all(best[k][0] and best[k][0] > 1 for k in ("1", "X", "2")):
            consensus = _odds_consensus_from_books(consensus_rows)
            book_names = sorted({str(best[k][1]) for k in ("1", "X", "2") if best[k][1]})
            source = f"The Odds API (best prices; {len(consensus_rows)}-book consensus)"
            return {
                "o1": round(best["1"][0], 3), "ox": round(best["X"][0], 3),
                "o2": round(best["2"][0], 3),
                "o25_ov": round(best_totals["over"][0], 3) if best_totals["over"][0] else None,
                "o25_un": round(best_totals["under"][0], 3) if best_totals["under"][0] else None,
                "source": source, "event_id": game.get("id"),
                "consensus_probs": consensus,
                "best_price_books": {k: best[k][1] for k in ("1", "X", "2")},
                "totals_books": {k: best_totals[k][1] for k in ("over", "under")},
                "bookmaker_count": len(consensus_rows),
            }
    if debug:
        st.caption(f"🐛 OddsAPI: {hn} vs {an} için 1X2 oranları bulunamadı ({sport_key})")
    return None


def _market_outcome_key(market_key, label):
    """Normalize The Odds API market outcome names to HT/FT or exact-score keys."""
    import re as _re
    s = str(label or "").strip()
    if market_key == "halftime_fulltime":
        parts = _re.split(r"\s*(?:/|>|→)\s*", s)
        if len(parts) != 2:
            parts = _re.split(r"\s+-\s+", s)
        if len(parts) != 2:
            return None
        def result_token(value):
            v = value.strip().lower()
            if v in ("1", "home", "home win", "h") or "home" in v:
                return "1"
            if v in ("x", "draw", "tie", "d", "drawn") or "draw" in v or "tie" in v:
                return "X"
            if v in ("2", "away", "away win", "a") or "away" in v:
                return "2"
            return None
        first, second = result_token(parts[0]), result_token(parts[1])
        return f"{first}/{second}" if first and second else None
    if market_key in ("correct_score", "correct_score_h1"):
        m = _re.search(r"(?<!\d)(\d{1,2})\s*[-:–]\s*(\d{1,2})(?!\d)", s)
        if m:
            return f"{int(m.group(1))}-{int(m.group(2))}"
        if "other" in s.lower():
            return "__OTHER__"
    return None


def _summarize_special_market(book_rows, min_book_outcomes=1, require_other=False):
    """Aggregate one market's bookmaker prices and margin-removed probabilities."""
    if not book_rows:
        return {"best_odds": {}, "best_book": {}, "consensus_pct": {},
                "bookmaker_count": 0, "outcome_count": 0, "available": False}
    best_odds, best_book, probability_rows = {}, {}, []
    for book, prices in book_rows:
        valid = {k: float(v) for k, v in prices.items()
                 if v is not None and math.isfinite(float(v)) and float(v) > 1.0}
        for key, price in valid.items():
            if key not in best_odds or price > best_odds[key]:
                best_odds[key] = round(price, 3)
                best_book[key] = book
        complete_enough = len(valid) >= min_book_outcomes and (not require_other or "__OTHER__" in valid)
        if complete_enough:
            inverses = {k: 1.0 / v for k, v in valid.items()}
            denom = sum(inverses.values())
            if denom > 0:
                probability_rows.append({k: v / denom * 100.0 for k, v in inverses.items()})
    counts = {}
    for row in probability_rows:
        for key, value in row.items():
            counts.setdefault(key, []).append(value)
    consensus_pct = {k: round(sum(v) / len(v), 3) for k, v in counts.items() if v}
    return {"best_odds": best_odds, "best_book": best_book,
            "consensus_pct": consensus_pct, "bookmaker_count": len(probability_rows),
            "outcome_count": max((len(prices) for _, prices in book_rows), default=0),
            "available": bool(best_odds)}


@st.cache_data(ttl=900, show_spinner=False)
def fetch_odds_api_special_markets(api_key, sport_key, event_id):
    """Fetch supported HT/FT and correct-score odds for one event; never fabricate markets."""
    if not api_key or not sport_key or not event_id:
        return {"available": False, "reason": "Etkinlik kimliği veya API anahtarı yok.", "markets": {}}
    params = {"apiKey": api_key, "regions": "eu",
              "markets": "halftime_fulltime,correct_score,correct_score_h1",
              "oddsFormat": "decimal",
              "bookmakers": "bet365,pinnacle,unibet,williamhill,betfair"}
    url = f"{ODDS_API_BASE}/sports/{sport_key}/events/{event_id}/odds/"
    try:
        response = requests.get(url, params=params, timeout=20)
        if response.status_code != 200:
            note = "Pazar bulunamadı veya API planı bu pazarı desteklemiyor."
            if response.status_code in (401, 403, 422):
                note = f"Pazar erişilemedi (HTTP {response.status_code}); anahtar, plan veya kapsam kontrol edilmeli."
            return {"available": False, "reason": note, "http_status": response.status_code, "markets": {}}
        payload = response.json()
        if isinstance(payload, list):
            payload = payload[0] if payload else {}
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            payload = payload["data"]
        if not isinstance(payload, dict):
            return {"available": False, "reason": "Beklenmeyen API yanıtı.", "markets": {}}
        collected = {"halftime_fulltime": [], "correct_score_h1": [], "correct_score": []}
        for bookmaker in payload.get("bookmakers", []) or []:
            title = bookmaker.get("title", bookmaker.get("key", "Bilinmeyen bookmaker"))
            for market in bookmaker.get("markets", []) or []:
                mkey = market.get("key")
                if mkey not in collected:
                    continue
                prices = {}
                for outcome in market.get("outcomes", []) or []:
                    price = _safe_float(outcome.get("price"))
                    outcome_key = _market_outcome_key(mkey, outcome.get("name"))
                    if outcome_key and price and price > 1.0:
                        prices[outcome_key] = price
                # Score markets commonly expose an 'Other' outcome; keep it in
                # overround removal so individual correct-score probabilities aren't inflated.
                if prices:
                    # Keep real individual prices even when the book's market is
                    # incomplete; completeness thresholds apply only to consensus.
                    collected[mkey].append((title, prices))
        markets = {
            "halftime_fulltime": _summarize_special_market(collected["halftime_fulltime"], 9),
            "correct_score_h1": _summarize_special_market(collected["correct_score_h1"], 15, require_other=True),
            "correct_score": _summarize_special_market(collected["correct_score"], 20, require_other=True),
        }
        available = any(m.get("available") for m in markets.values())
        return {"available": available, "reason": None if available else "Bu maçta ilgili pazarlar/bahis şirketleri tarafından oran yayımlanmamış.",
                "event_id": event_id, "source": "The Odds API", "markets": markets}
    except requests.RequestException:
        return {"available": False, "reason": "Özel pazar API isteği başarısız; oran uydurulmadı.", "markets": {}}
    except (ValueError, TypeError, KeyError):
        return {"available": False, "reason": "Özel pazar yanıtı çözümlenemedi; oran uydurulmadı.", "markets": {}}

def _btts_side(label):
    s_ = str(label or "").strip().lower()
    if s_ in ("yes", "evet", "var", "y"):
        return "yes"
    if s_ in ("no", "hayır", "hayir", "yok", "n"):
        return "no"
    return None


@st.cache_data(ttl=900, show_spinner=False)
def fetch_odds_api_btts_market(api_key, sport_key, event_id):
    """MAÇ SONU KG (market 'btts', Yes/No) — mevcut The Odds API tek-etkinlik endpoint'i ve mevcut anahtar.

    Not: The Odds API dokümantasyonunda ilk yarı KG için ayrı bir pazar anahtarı yoktur;
    bu yüzden İY KG burada istenmez, oran uydurulmaz.
    """
    if not api_key or not sport_key or not event_id:
        return {"available": False, "reason": "Etkinlik kimliği veya API anahtarı yok.", "summary": None}
    params = {"apiKey": api_key, "regions": "eu", "markets": "btts", "oddsFormat": "decimal"}
    url = f"{ODDS_API_BASE}/sports/{sport_key}/events/{event_id}/odds/"
    try:
        response = requests.get(url, params=params, timeout=20)
        if response.status_code != 200:
            return {"available": False, "reason": f"MS KG pazarı erişilemedi (HTTP {response.status_code}).", "summary": None}
        payload = response.json()
        if isinstance(payload, list):
            payload = payload[0] if payload else {}
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            payload = payload["data"]
        if not isinstance(payload, dict):
            return {"available": False, "reason": "Beklenmeyen API yanıtı.", "summary": None}
        rows = []
        for bookmaker in payload.get("bookmakers", []) or []:
            title = bookmaker.get("title", bookmaker.get("key", "Bilinmeyen bookmaker"))
            for market in bookmaker.get("markets", []) or []:
                if market.get("key") != "btts":
                    continue
                prices = {}
                for outcome in market.get("outcomes", []) or []:
                    side = _btts_side(outcome.get("name"))
                    price = _safe_float(outcome.get("price"))
                    if side and price and price > 1.0:
                        prices[side] = price
                if prices:
                    rows.append((title, prices))
        summary = _summarize_special_market(rows, 2)
        if not summary.get("available"):
            return {"available": False, "reason": "Bu maçta MS KG oranı yayımlanmamış.", "summary": None}
        return {"available": True, "reason": None, "summary": summary}
    except requests.RequestException:
        return {"available": False, "reason": "MS KG API isteği başarısız; oran uydurulmadı.", "summary": None}
    except (ValueError, TypeError, KeyError):
        return {"available": False, "reason": "MS KG yanıtı çözümlenemedi; oran uydurulmadı.", "summary": None}


def _af_btts_from_odds(odds_data):
    """API-Football /odds: MS KG (bet 8), İY KG (bet 34) ve varsa İY KG / MS KG birleşik pazarı."""
    ms_rows, iy_rows, combo_rows = [], [], []
    for item in odds_data or []:
        for bm in (item.get("bookmakers", []) or []):
            title = bm.get("name", "API-Football")
            for bet in (bm.get("bets", []) or []):
                name = " ".join(str(bet.get("name", "")).lower().replace("to score", "score").split())
                bid = bet.get("id")
                is_combo = ("both teams" in name and "second half" not in name
                            and any(t in name for t in ("half time/full time", "halftime/fulltime", "ht/ft",
                                                        "first half/full", "1st half/full", "half/full")))
                if is_combo:
                    target = combo_rows
                elif (bid == 8 and "both teams" in name) or name == "both teams score":
                    target = ms_rows
                elif ((bid == 34 and "both teams" in name)
                      or name in ("both teams score - first half", "both teams score first half",
                                  "both teams score - 1st half")):
                    target = iy_rows
                else:
                    continue
                prices = {}
                for v in (bet.get("values", []) or []):
                    odd = _safe_float(v.get("odd"))
                    if not odd or odd <= 1.0:
                        continue
                    raw = str(v.get("value", ""))
                    if target is combo_rows:
                        parts = [x.strip() for x in raw.split("/")]
                        sides = [_btts_side(x) for x in parts] if len(parts) == 2 else []
                        if len(sides) == 2 and all(sides):
                            prices[f"{sides[0]}/{sides[1]}"] = odd
                    else:
                        side = _btts_side(raw)
                        if side:
                            prices[side] = odd
                if prices:
                    target.append((title, prices))
    summ = lambda rows: (_summarize_special_market(rows, 2) if rows else None)
    ok = lambda x: x if x and x.get("available") else None
    return ok(summ(ms_rows)), ok(summ(iy_rows)), ok(summ(combo_rows))


def get_btts_market_odds(odds_api_key, sport_key, event_id, af_key=None, af_fixture_id=None):
    """İY KG / MS KG ve birleşik İY KG–MS KG için GERÇEK oranları mevcut sağlayıcılardan toplar."""
    out = {"ms": None, "iy": None, "combo": None, "notes": []}
    if odds_api_key and sport_key and event_id:
        res = fetch_odds_api_btts_market(odds_api_key, sport_key, event_id)
        if res.get("available") and res.get("summary"):
            out["ms"] = dict(res["summary"], source="The Odds API")
        elif res.get("reason"):
            out["notes"].append(f"MS KG — The Odds API: {res['reason']}")
    if af_key and af_fixture_id and not _af_is_suspended(af_key):
        try:
            ms_s, iy_s, combo_s = _af_btts_from_odds(af_get("odds", {"fixture": af_fixture_id}, af_key))
        except Exception:
            ms_s = iy_s = combo_s = None
        if out["ms"] is None and ms_s:
            out["ms"] = dict(ms_s, source="API-Football")
        if iy_s:
            out["iy"] = dict(iy_s, source="API-Football")
        if combo_s:
            out["combo"] = dict(combo_s, source="API-Football")
    if out["combo"] is None:
        out["notes"].append("İY KG / MS KG birleşik pazar oranı mevcut sağlayıcılarda bulunamadı"
                            + (" (eşdeğer tekil pazar oranı kullanıldı)." if (out["iy"] or out["ms"]) else "."))
    return out


@st.cache_data(ttl=1800, show_spinner=False)
def get_sofascore_odds(hn, an, match_date):
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
                          "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1",
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.sofascore.com/",
        }
        r = requests.get(
            f"https://api.sofascore.com/api/v1/sport/football/scheduled-events/{match_date}",
            headers=headers, timeout=20
        )
        if r.status_code != 200:
            if debug: st.caption(f"🐛 SofaScore HTTP {r.status_code}")
            return None

        events = r.json().get("events", [])
        if debug: st.caption(f"🐛 SofaScore {match_date}: {len(events)} maç")

        target_id = None
        for ev in events:
            h_name = ev.get("homeTeam",{}).get("name","")
            a_name = ev.get("awayTeam",{}).get("name","")
            if fuzzy_match_team(h_name, hn) and fuzzy_match_team(a_name, an):
                target_id = ev.get("id")
                if debug: st.caption(f"🐛 SofaScore maç bulundu: {h_name} vs {a_name} id={target_id}")
                break

        if not target_id:
            if debug: st.caption(f"🐛 SofaScore: {hn} vs {an} bulunamadı")
            return None

        r2 = requests.get(
            f"https://api.sofascore.com/api/v1/event/{target_id}/odds/1/all",
            headers=headers, timeout=20
        )
        if r2.status_code != 200:
            if debug: st.caption(f"🐛 SofaScore odds HTTP {r2.status_code}")
            return None

        odds_data = r2.json()
        o1 = ox = o2 = None
        markets = odds_data.get("markets", []) or odds_data.get("oddgroups", [])

        for market in markets:
            mname = (market.get("marketName") or market.get("name") or "").lower()
            if "1x2" not in mname and "full time" not in mname and "match winner" not in mname:
                continue
            choices = market.get("choices") or market.get("odds") or []
            for ch in choices:
                name = (ch.get("name") or ch.get("choice") or "").strip()
                val = _safe_float(ch.get("decimalValue") or ch.get("decimal") or ch.get("odd"))
                if not val or val <= 1.0:
                    continue
                if name in ("1", "Home"):    o1 = val
                elif name in ("X", "Draw"): ox = val
                elif name in ("2", "Away"): o2 = val
            if o1 and ox and o2:
                break

        if o1 and ox and o2:
            src = odds_data.get("provider",{}).get("name","SofaScore")
            if debug: st.caption(f"🐛 SofaScore [{src}]: 1={o1} X={ox} 2={o2}")
            return {
                "o1": round(o1,2), "ox": round(ox,2), "o2": round(o2,2),
                "o25_ov": None, "o25_un": None,
                "source": f"SofaScore ({src})"
            }
        if debug: st.caption(f"🐛 SofaScore: oranlar parse edilemedi")
        return None

    except Exception as e:
        if debug: st.caption(f"🐛 SofaScore error: {e}")
        return None

@st.cache_data(ttl=86400, show_spinner=False)
def fetch_season_csv(couk_code, season_code):
    url = f"https://www.football-data.co.uk/mmz4281/{season_code}/{couk_code}.csv"
    try:
        import io, csv
        r = requests.get(url, timeout=15)
        if r.status_code != 200:
            return []
        try:    text = r.content.decode("utf-8")
        except: text = r.content.decode("latin-1")
        rows = list(csv.DictReader(io.StringIO(text)))
        return [row for row in rows
                if row.get("FTHG","").strip() and row.get("HTHG","").strip()]
    except:
        return []

@st.cache_data(ttl=86400, show_spinner=False)
def fetch_all_seasons(couk_code, n_seasons=3):
    all_rows = []
    for sc in SEASON_CODES[:n_seasons]:
        rows = fetch_season_csv(couk_code, sc)
        all_rows.extend(rows)
    return all_rows

def fuzzy_match_team(name1, name2):
    def norm(s):
        s = s.lower().strip()
        replacements = [
            (" fc",""),("fc ",""),(" afc",""),("afc ",""),(" utd",""),
            (" united",""),(" city",""),(" town",""),(" cf",""),(" sc",""),
            (" & hove albion",""),(" albion",""),(" athletic",""),
            (" wanderers",""),(" rovers",""),(" hotspur",""),
            ("manchester ","man "),("tottenham","spurs"),
            ("wolverhampton","wolves"),("leicester","leicester"),
            ("nottingham","nott'm"),("nott'm","notm"),
            ("paris saint-germain","psg"),("paris sg","psg"),
            ("inter milan","inter"),("ac milan","milan"),
            ("atletico","atl"),("real madrid","real"),
            ("bayer leverkusen","leverkusen"),
        ]
        for old, new in replacements:
            s = s.replace(old, new)
        return s.strip()

    n1, n2 = norm(name1), norm(name2)
    if n1 == n2: return True

    # Substring match is only safe if the names are close in length —
    # otherwise "inter" matches "inter miami", "real" matches "real sociedad"
    # and odds get attached to the wrong fixture.
    if len(n1) >= 4 and n1 in n2 and len(n2) - len(n1) <= 4: return True
    if len(n2) >= 4 and n2 in n1 and len(n1) - len(n2) <= 4: return True

    # Word-overlap: ALL significant (len>=4) words of the SHORTER name
    # must appear in the longer name's word set — not just one shared word.
    w1 = [w for w in n1.split() if len(w) >= 4]
    w2 = [w for w in n2.split() if len(w) >= 4]
    if w1 and w2:
        shorter, longer = (set(w1), set(w2)) if len(w1) <= len(w2) else (set(w2), set(w1))
        if shorter and shorter.issubset(longer):
            return True

    return False

def match_odds_to_fixture(fixtures_odds, h_name, a_name):
    for key, info in fixtures_odds.items():
        fh, fa = info["home"], info["away"]
        if fuzzy_match_team(fh, h_name) and fuzzy_match_team(fa, a_name):
            return info
    return None

def auto_pattern_search(couk_code, o1, ox, o2, n_seasons=3, tol=0.25):
    all_rows = fetch_all_seasons(couk_code, n_seasons)
    if not all_rows:
        return None, 0
    matched = find_similar_odds_matches(all_rows, o1, ox, o2, tol=tol)
    if not matched:
        return None, len(all_rows)
    pattern = analyze_score_patterns(matched, o1, ox, o2)
    return pattern, len(all_rows)

def _safe_float(val, default=None):
    try:
        return float(str(val).strip())
    except:
        return default

def find_similar_odds_matches(rows, o1_target, ox_target, o2_target, tol=0.25):
    matched = []
    for row in rows:
        h_odds = _safe_float(row.get("B365H") or row.get("AvgH") or row.get("PSH") or row.get("IWH") or row.get("VCH"))
        d_odds = _safe_float(row.get("B365D") or row.get("AvgD") or row.get("PSD") or row.get("IWD") or row.get("VCD"))
        a_odds = _safe_float(row.get("B365A") or row.get("AvgA") or row.get("PSA") or row.get("IWA") or row.get("VCA"))

        if not h_odds or not d_odds or not a_odds:
            continue
        if h_odds <= 1.0 or d_odds <= 1.0 or a_odds <= 1.0:
            continue

        if (abs(h_odds - float(o1_target)) <= tol and
            abs(d_odds - float(ox_target)) <= tol and
            abs(a_odds - float(o2_target)) <= tol):
            row["_b365h"] = h_odds
            row["_b365d"] = d_odds
            row["_b365a"] = a_odds
            matched.append(row)

    return matched

def analyze_score_patterns(matched_rows, o1, ox, o2):
    if not matched_rows:
        return None

    from collections import Counter, defaultdict

    ms_scores  = Counter()
    ht_scores  = Counter()
    results    = Counter()
    valid_rows = 0
    ht_results = Counter()
    turnovers  = defaultdict(int)
    o15_hits = o25_hits = o35_hits = btts_hits = ht_o05_hits = ht_o15_hits = 0
    ht_btts_hits = 0

    for row in matched_rows:
        try:
            fthg = int(float(row.get("FTHG","0")))
            ftag = int(float(row.get("FTAG","0")))
            hthg = int(float(row.get("HTHG","0")))
            htag = int(float(row.get("HTAG","0")))
        except:
            continue

        valid_rows += 1
        ms_scores[f"{fthg}-{ftag}"] += 1
        ht_scores[f"{hthg}-{htag}"] += 1

        if fthg > ftag:   results["1"] += 1
        elif fthg < ftag: results["2"] += 1
        else:             results["X"] += 1

        if hthg > htag:   ht_results["1"] += 1
        elif hthg < htag: ht_results["2"] += 1
        else:             ht_results["X"] += 1

        iy_r = "1" if hthg>htag else ("2" if hthg<htag else "X")
        ms_r = "1" if fthg>ftag else ("2" if fthg<ftag else "X")
        combo = f"{iy_r}/{ms_r}"
        turnovers[combo] += 1

        total_g = fthg + ftag
        if total_g > 1: o15_hits += 1
        if total_g > 2: o25_hits += 1
        if total_g > 3: o35_hits += 1
        if fthg > 0 and ftag > 0: btts_hits += 1
        ht_total = hthg + htag
        if ht_total > 0: ht_o05_hits += 1
        if ht_total > 1: ht_o15_hits += 1
        if hthg > 0 and htag > 0: ht_btts_hits += 1

    n = valid_rows
    if n <= 0:
        return None

    def pcts(counter, total):
        return {k: round(v/total*100, 1) for k,v in counter.most_common(10)}

    ms_top  = pcts(ms_scores,  n)
    ht_top  = pcts(ht_scores,  n)
    res_pct = {k: round(v/n*100,1) for k,v in results.items()}
    htr_pct = {k: round(v/n*100,1) for k,v in ht_results.items()}
    trn_pct = {k: round(v/n*100,1) for k,v in sorted(turnovers.items(), key=lambda x:-x[1])[:9]}

    notable = []
    for combo, pct in trn_pct.items():
        iy_p, ms_p = combo.split("/")
        if iy_p != ms_p and pct >= 8:
            notable.append((combo, pct))

    try:
        imp_h = round(1/float(o1)/(1/float(o1)+1/float(ox)+1/float(o2))*100, 1)
    except:
        imp_h = 0

    upsets = round((results.get("2",0) + results.get("X",0)*0.5) / n * 100, 1) if n > 0 else 0

    return {
        "n": n,
        "ms_top":   ms_top,
        "ht_top":   ht_top,
        "ms_all_pct": {k: round(v / n * 100, 2) for k, v in ms_scores.items()},
        "ht_all_pct": {k: round(v / n * 100, 2) for k, v in ht_scores.items()},
        "res_pct":  res_pct,
        "htr_pct":  htr_pct,
        "trn_pct":  trn_pct,
        "notable_turnovers": notable,
        "upset_rate": upsets,
        "imp_h": imp_h,
        # Gerçek geçmiş maç isabet oranları — kullanıcının istediği radarlar
        # (2.5 ÜST, İY 1.5 ÜST, KG VAR) için gerçek örneklem, tahmin değil.
        "hist_o15": round(o15_hits / n * 100, 1) if n else 0,
        "hist_o25": round(o25_hits / n * 100, 1) if n else 0,
        "hist_o35": round(o35_hits / n * 100, 1) if n else 0,
        "hist_btts": round(btts_hits / n * 100, 1) if n else 0,
        "hist_ht_o05": round(ht_o05_hits / n * 100, 1) if n else 0,
        "hist_ht_o15": round(ht_o15_hits / n * 100, 1) if n else 0,
        "hist_ht_btts": round(ht_btts_hits / n * 100, 1) if n else 0,
    }

def odds_provenance(odds_source: str):
    """
    Single source of truth for 'is this a real bookmaker odd or a model
    estimate?' — used everywhere odds are labeled (pattern panel, odds
    panel, match-list chip) so the real/estimated distinction can never
    drift out of sync between UI locations again.
    """
    s = (odds_source or "").lower()
    if "bet365" in s:
        return {"cls": "bet365", "icon": "🔵 Bet365", "is_real": True, "label": "GERÇEK ORAN"}
    if "the odds api" in s or "pinnacle" in s or "unibet" in s or "williamhill" in s:
        return {"cls": "bet365", "icon": f"🟢 {odds_source[:24]}", "is_real": True, "label": "GERÇEK ORAN"}
    if "football-data.co.uk" in s:
        return {"cls": "bet365", "icon": f"📊 {odds_source[:24]}", "is_real": True, "label": "GERÇEK ORAN"}
    if "(espn)" in s:
        return {"cls": "", "icon": f"🟢 {odds_source[:24]}", "is_real": True, "label": "GERÇEK ORAN"}
    if "sofascore" in s:
        return {"cls": "", "icon": f"📊 {odds_source[:24]}", "is_real": True, "label": "GERÇEK ORAN"}
    if s == "manuel":
        return {"cls": "", "icon": "✏️ Manuel Giriş", "is_real": True, "label": "MANUEL"}
    if "groq" in s or "model" in s:
        return {"cls": "", "icon": "⚠️ MODEL TAHMİNİ", "is_real": False, "label": "ORAN BULUNAMADI — TAHMİN"}
    return {"cls": "", "icon": "⚠️ KAYNAK YOK", "is_real": False, "label": "ORAN BULUNAMADI"}


def render_pattern_panel(pattern, o1, ox, o2, h, a, odds_source="football-data.co.uk"):
    if not pattern:
        st.info("Bu oran aralığı için yeterli geçmiş maç bulunamadı.")
        return

    prov = odds_provenance(odds_source)
    if not prov["is_real"]:
        st.warning("⚠️ Bu maç için gerçek bookmaker oranı yok — oran-pattern analizi "
                   "model tahmini üzerinden yapılamaz, bu bölüm atlandı.")
        return

    n   = pattern["n"]
    res = pattern["res_pct"]
    htr = pattern["htr_pct"]
    mono = "JetBrains Mono,monospace"

    src_cls  = prov["cls"]
    src_icon = f'{prov["icon"]} · {prov["label"]}'

    header_html = (
        f'<div class="pattern-wrap">'
        f'<div class="pattern-header">'
        f'<span class="pattern-badge b365">ORAN PATTERN</span>'
        f'<span class="pattern-title">Benzer Bet365 Oranlarında Geçmiş Maçlar</span>'
        f'<span class="pattern-n">{n} maç analiz edildi</span>'
        f'</div>'
        f'<div class="pattern-odds-row">'
        f'<div class="pat-odd-box home"><span class="pat-odd-lbl">{h[:12]}</span>'
        f'<span class="pat-odd-val">{o1}</span></div>'
        f'<span class="pat-odd-sep">·</span>'
        f'<div class="pat-odd-box draw"><span class="pat-odd-lbl">Beraberlik</span>'
        f'<span class="pat-odd-val">{ox}</span></div>'
        f'<span class="pat-odd-sep">·</span>'
        f'<div class="pat-odd-box away"><span class="pat-odd-lbl">{a[:12]}</span>'
        f'<span class="pat-odd-val">{o2}</span></div>'
        f'<span class="pat-src {src_cls}">{src_icon} · ±0.25 tolerans</span>'
        f'</div>'
    )

    def res_trio(res_dict, home_lbl, away_lbl, prefix=""):
        total_n = n
        return (
            f'<div class="pat-res-trio">'
            f'<div class="pat-res-box pat-home">'
            f'<div class="prb-lbl">{prefix}{home_lbl[:10]}</div>'
            f'<div class="prb-big">%{res_dict.get("1",0)}</div>'
            f'<div class="prb-cnt">{round(res_dict.get("1",0)*total_n/100)} maç</div>'
            f'</div>'
            f'<div class="pat-res-box pat-draw">'
            f'<div class="prb-lbl">{prefix}Beraberlik</div>'
            f'<div class="prb-big">%{res_dict.get("X",0)}</div>'
            f'<div class="prb-cnt">{round(res_dict.get("X",0)*total_n/100)} maç</div>'
            f'</div>'
            f'<div class="pat-res-box pat-away">'
            f'<div class="prb-lbl">{prefix}{away_lbl[:10]}</div>'
            f'<div class="prb-big">%{res_dict.get("2",0)}</div>'
            f'<div class="prb-cnt">{round(res_dict.get("2",0)*total_n/100)} maç</div>'
            f'</div>'
            f'</div>'
        )

    def skor_bar_list(scores_dict, fill_color):
        if not scores_dict:
            return '<div style="font-size:.78rem;color:#9ab2c8">Veri yetersiz</div>'
        html = '<div class="skor-bar-list">'
        max_pct = max(scores_dict.values()) if scores_dict else 1
        for sc, pct in list(scores_dict.items())[:8]:
            bar_w = max(3, int(pct / max_pct * 100))
            cnt = max(1, round(pct * n / 100))
            html += (
                f'<div class="skor-bar-row">'
                f'<div class="skor-bar-key">{sc}</div>'
                f'<div class="skor-bar-track">'
                f'<div class="skor-bar-fill" style="width:{bar_w}%;background:{fill_color}"></div>'
                f'</div>'
                f'<div class="skor-bar-pct">%{pct}</div>'
                f'<div class="skor-bar-cnt">({cnt})</div>'
                f'</div>'
            )
        html += '</div>'
        return html

    def combo_grid_html(combos_dict):
        combo_desc = {
            "1/1": "Ev önde kalır","X/1": "Ber→Ev kazanır","2/1": "DEP→EV DÖNÜŞ",
            "1/X": "Ev→Beraberlik","X/X": "Her yarı ber.","2/X": "Dep→Beraberlik",
            "1/2": "EV→DEP DÖNÜŞ","X/2": "Ber→Dep kazanır","2/2": "Dep önde kalır",
        }
        html = '<div class="pat-combo-grid">'
        for k, pct in sorted(combos_dict.items(), key=lambda x: -x[1]):
            iy_r, ms_r = k.split("/")
            is_t = (iy_r != ms_r)
            cls  = "pat-combo-cell donus" if is_t and pct >= 8 else "pat-combo-cell"
            cnt  = round(pct * n / 100)
            html += (
                f'<div class="{cls}">'
                f'<div class="pcc-key">{k}</div>'
                f'<div class="pcc-pct">%{pct}</div>'
                f'<div class="pcc-cnt">{combo_desc.get(k,"")} ({cnt})</div>'
                f'</div>'
            )
        html += '</div>'
        return html

    notable_html = ""
    if pattern.get("notable_turnovers"):
        notable_html = '<div class="pat-sec"><div class="pat-sec-lbl">⚡ Öne Çıkan Dönüşler</div>'
        for combo, pct in pattern["notable_turnovers"]:
            cnt = round(pct * n / 100)
            label = "İY Dep → MS Ev Kazandı" if combo == "2/1" else \
                    "İY Ev → MS Dep Kazandı" if combo == "1/2" else \
                    f"Dönüş {combo}"
            notable_html += (
                f'<div class="notable-row">'
                f'<div class="notable-combo">{combo}</div>'
                f'<div class="notable-text">{label} — bu oran aralığında</div>'
                f'<div class="notable-pct">%{pct}</div>'
                f'<div class="notable-cnt">({cnt}/{n})</div>'
                f'</div>'
            )
        notable_html += '</div>'

    body_html = (
        f'{header_html}'
        f'<div class="pattern-body">'

        f'<div class="pat-sec">'
        f'<div class="pat-sec-lbl">Maç Sonu Sonuçları — Bu oran aralığında {n} maçta</div>'
        + res_trio(res, h, a, prefix="MS ") +
        f'</div>'

        f'<div class="pat-sec">'
        f'<div class="pat-sec-lbl">İlk Yarı Sonuçları — Aynı {n} maçta</div>'
        + res_trio(htr, h, a, prefix="İY ") +
        f'</div>'

        f'<div class="pat-sec">'
        f'<div class="pat-sec-lbl">İY / MS Kombinasyonları — Dönüş Analizi (turuncu = dönüş)</div>'
        + combo_grid_html(pattern["trn_pct"]) +
        f'</div>'

        + notable_html +

        f'<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px">'
        f'<div class="pat-sec">'
        f'<div class="pat-sec-lbl">Maç Sonu Skor Dağılımı</div>'
        + skor_bar_list(pattern["ms_top"], "#3ecf7a") +
        f'</div>'
        f'<div class="pat-sec">'
        f'<div class="pat-sec-lbl">İlk Yarı Skor Dağılımı</div>'
        + skor_bar_list(pattern["ht_top"], "#a78bfa") +
        f'</div></div>'

        f'<div style="font-size:.78rem;color:#8fa9c1;margin-top:8px;text-align:right;padding-top:6px;border-top:1px solid #1c2e44">'
        f'Sürpriz oranı (favori kaybet/berabere): %{pattern["upset_rate"]}'
        f'</div>'

        f'</div></div>'
    )

    st.markdown(body_html, unsafe_allow_html=True)

def odds_implied_probs(o1, ox, o2):
    try:
        f1, fx, f2 = 1/float(o1), 1/float(ox), 1/float(o2)
        margin = f1 + fx + f2
        return {
            "p1":  round(f1/margin*100, 1),
            "px":  round(fx/margin*100, 1),
            "p2":  round(f2/margin*100, 1),
            "vig": round((margin - 1)*100, 2),
        }
    except:
        return None

def odds_value_score(model_pct, implied_pct):
    if not implied_pct or implied_pct == 0: return None
    edge = model_pct - implied_pct
    kelly = edge / (100 - implied_pct) if edge > 0 else 0
    return {"edge": round(edge, 1), "kelly": round(kelly*100, 1)}

def odds_risk_level(o1, ox, o2):
    try:
        vals = [float(o1), float(ox), float(o2)]
        lo = min(vals)
        if lo < 1.40: return "DÜŞÜK", "Belirgin favori (oran < 1.40)"
        if lo < 1.80: return "ORTA-DÜŞÜK", "Hafif favori"
        if lo < 2.20: return "ORTA", "Dengeli maç"
        return "YÜKSEK", "Açık maç — her sonuç mümkün"
    except:
        return "BİLİNMİYOR", "Oran verisi yok"

def odds_deviation(sources):
    valid = [v for v in sources if v is not None]
    if len(valid) < 2: return None
    return round(max(valid) - min(valid), 3)

def estimate_odds_with_groq(h, a, stats, hf, af, h2h, h_stand, a_stand):
    fv = lambda d,k,dv=0: d.get(k,dv) if d else dv
    hs = h_stand or {}; as_ = a_stand or {}

    hxg_real = fv(hf,'avg_gf',1.2)
    axg_real = fv(af,'avg_gf',1.0)

    mini_prompt = f"""Sen bir profesyonel futbol bahis analistisin.
Bu maç için Bet365 tarzı gerçekçi piyasa oranı tahmin et.
SADECE 3 satır yaz, başka HİÇBİR ŞEY yazma.

MAÇ: {h} (Ev) vs {a} (Deplasman)
Poisson model: 1=%{stats['p1']} X=%{stats['px']} 2=%{stats['p2']}
xG tahmini: {h}={hxg_real} gol/maç | {a}={axg_real} gol/maç
{h} form: {fv(hf,'form_str','?')} son5={fv(hf,'pts5',0)}/15 puan
{a} form: {fv(af,'form_str','?')} son5={fv(af,'pts5',0)}/15 puan
Lig sırası: {h}={hs.get('position','?')} | {a}={as_.get('position','?')}

Cevap SADECE şu 3 satır:
1: [oran]
X: [oran]
2: [oran]"""

    if GROQ_KEY:
        try:
            r = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {GROQ_KEY}", "Content-Type": "application/json"},
                json={"model": "llama-3.1-8b-instant",
                      "messages": [{"role": "user", "content": mini_prompt}],
                      "temperature": 0.05, "max_tokens": 40},
                timeout=30
            )
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"].strip()
            import re
            o1 = ox = o2 = None
            for line in text.splitlines():
                line = line.strip()
                m1 = re.match(r'^1\s*:\s*([0-9]+\.?[0-9]*)$', line)
                mx = re.match(r'^X\s*:\s*([0-9]+\.?[0-9]*)$', line)
                m2 = re.match(r'^2\s*:\s*([0-9]+\.?[0-9]*)$', line)
                if m1: o1 = round(float(m1.group(1)), 2)
                if mx: ox = round(float(mx.group(1)), 2)
                if m2: o2 = round(float(m2.group(1)), 2)
            if o1 and ox and o2:
                if 1.05 <= o1 <= 25 and 1.05 <= ox <= 25 and 1.05 <= o2 <= 25:
                    implied_sum = 1/o1 + 1/ox + 1/o2
                    if 1.02 <= implied_sum <= 1.20:
                        return {"o1": o1, "ox": ox, "o2": o2,
                                "o25_ov": None, "o25_un": None,
                                "source": "groq-tahmin"}
        except:
            pass

    try:
        p1 = max(5, stats["p1"]) / 100
        px = max(5, stats["px"]) / 100
        p2 = max(5, stats["p2"]) / 100
        total = p1 + px + p2
        p1 /= total; px /= total; p2 /= total
        margin = 1.08
        o1_calc = round(1 / p1 / margin, 2)
        ox_calc = round(1 / px / margin, 2)
        o2_calc = round(1 / p2 / margin, 2)
        if 1.05 <= o1_calc <= 20 and 1.05 <= ox_calc <= 20 and 1.05 <= o2_calc <= 20:
            return {
                "o1": o1_calc, "ox": ox_calc, "o2": o2_calc,
                "o25_ov": None, "o25_un": None,
                "source": "model-tahmin"
            }
    except:
        pass
    return None

def analyze_odds(o1, ox, o2, model_stats, h_name, a_name, market_consensus=None):
    if not o1 or not ox or not o2:
        return None

    # Best prices and consensus probabilities are different objects. When a
    # multi-book consensus exists, use it as the market baseline for model edge.
    imp = (dict(market_consensus) if isinstance(market_consensus, dict)
           and all(market_consensus.get(k) is not None for k in ("p1", "px", "p2"))
           else odds_implied_probs(o1, ox, o2))
    if not imp:
        return None

    risk_lv, risk_why = odds_risk_level(o1, ox, o2)

    v1 = odds_value_score(model_stats["p1"], imp["p1"])
    vx = odds_value_score(model_stats["px"], imp["px"])
    v2 = odds_value_score(model_stats["p2"], imp["p2"])

    values = [
        ("1", h_name, v1, float(o1)),
        ("X", "Beraberlik", vx, float(ox)),
        ("2", a_name, v2, float(o2)),
    ]
    best_value = max(
        [(k, n, v, o) for k, n, v, o in values if v and v["edge"] > 0],
        key=lambda x: x[2]["edge"],
        default=None
    )

    try:
        o1f, oxf, o2f = float(o1), float(ox), float(o2)
        if o1f < o2f and o1f < oxf:
            fav, fav_odd = "home", o1f
        elif o2f < o1f and o2f < oxf:
            fav, fav_odd = "away", o2f
        else:
            fav, fav_odd = "draw", oxf
    except:
        fav, fav_odd = "unknown", 0

    try:
        underdog_odd = max(float(o1), float(o2))
        upset_risk = "YÜKSEK" if underdog_odd < 3.5 else "ORTA" if underdog_odd < 5.0 else "DÜŞÜK"
    except:
        upset_risk = "BİLİNMİYOR"

    movement_signals = []
    try:
        if o1f < 1.60 and model_stats["p1"] < imp["p1"] - 5:
            movement_signals.append(f"⚠️ Piyasa {h_name}'i %{imp['p1']} gösteriyor ama model %{model_stats['p1']} — aşırı fiyatlanmış")
        if o2f < 1.80 and model_stats["p2"] < imp["p2"] - 5:
            movement_signals.append(f"⚠️ Piyasa {a_name}'i %{imp['p2']} gösteriyor ama model %{model_stats['p2']} — aşırı fiyatlanmış")
        if abs(model_stats["p1"] - imp["p1"]) < 3 and abs(model_stats["p2"] - imp["p2"]) < 3:
            movement_signals.append("✅ Model ve piyasa uyumlu — güvenilir fiyatlama")
    except:
        pass

    signals = []
    try:
        if o1f < 1.50 and model_stats["p1"] < 55:
            signals.append(f"🔴 {h_name} aşırı düşük oran ({o1f}) ama model sadece %{model_stats['p1']} — düşük value")
        if o1f < 1.50 and model_stats["p1"] >= 60:
            signals.append(f"🟢 {h_name} favorilik modelle örtüşüyor (%{model_stats['p1']}) — güvenilir")
        if 2.40 <= o2f <= 3.80 and model_stats["p2"] >= imp["p2"] + 6:
            signals.append(f"💎 {a_name} {o2f} oranda model piyasadan iyimser (tek başına value sayılmaz) — model %{model_stats['p2']} ama piyasa %{imp['p2']}")
        if 2.40 <= o1f <= 3.80 and model_stats["p1"] >= imp["p1"] + 6:
            signals.append(f"💎 {h_name} {o1f} oranda model piyasadan iyimser (tek başına value sayılmaz) — model %{model_stats['p1']} ama piyasa %{imp['p1']}")
        if oxf < 3.20 and model_stats["px"] >= imp["px"] + 8:
            signals.append(f"💎 Beraberlik {oxf} oranda model piyasadan iyimser (tek başına value sayılmaz) — model %{model_stats['px']}")
        if o1f > 4.0 and o2f > 4.0:
            signals.append("⚡ Her iki takım da yüksek oranlı — tamamen açık maç")
    except:
        pass

    return {
        "o1": o1, "ox": ox, "o2": o2,
        "imp": imp,
        "risk_level": risk_lv,
        "risk_why": risk_why,
        "v1": v1, "vx": vx, "v2": v2,
        "best_value": best_value,
        "fav": fav, "fav_odd": fav_odd,
        "upset_risk": upset_risk,
        "signals": signals,
        "movement": movement_signals,
    }

def odds_to_prompt_segment(oa, h, a):
    if not oa: return ""
    imp = oa["imp"]
    bv = oa["best_value"]
    bv_str = f"VALUE: {bv[0]}({bv[1]}) oran={bv[3]} edge=+%{bv[2]['edge']}" if bv else "Belirgin value yok"
    sigs = " | ".join(oa["signals"][:3]) if oa["signals"] else "Normal oran yapısı"
    return (f"ORANLAR: 1={oa['o1']} X={oa['ox']} 2={oa['o2']} | "
            f"ZIMNİ: 1=%{imp['p1']} X=%{imp['px']} 2=%{imp['p2']} Vig=%{imp['vig']} | "
            f"RİSK:{oa['risk_level']} | {bv_str} | SİNYAL:{sigs}")

def render_odds_panel(oa, h, a, model_stats):
    if not oa:
        return

    imp   = oa["imp"]
    mono  = "JetBrains Mono,monospace"
    _src  = oa.get("_source", "")
    _prov = odds_provenance(_src)
    _is_est = not _prov["is_real"]

    if _is_est:
        st.warning(f"⚠️ **ORAN BULUNAMADI** — gösterilen oran `{_src}` kaynaklı bir MODEL TAHMİNİDİR, "
                   f"gerçek bookmaker oranı değildir. Gerçek oran için: **The Odds API** key girin "
                   f"(the-odds-api.com, ücretsiz 500/ay) veya **Manuel Oran Giriş**'i kullanın.")
    else:
        st.success(f"✅ {_prov['label']}: **{_prov['icon']}** ({_src})")

    risk_color = {"DÜŞÜK":"#3ecf7a","ORTA-DÜŞÜK":"#86efac","ORTA":"#f5a623",
                  "YÜKSEK":"#f87171","BİLİNMİYOR":"#4a6880"}.get(oa["risk_level"],"#4a6880")

    def oran_box(label, odd, model_pct, imp_pct, val_obj, bg, border, color):
        edge_html = ""
        if val_obj and val_obj["edge"] > 0:
            edge_html = (f'<div style="font-size:.78rem;color:#34d399;margin-top:2px;font-weight:700">'
                         f'+%{val_obj["edge"]} VALUE</div>')
        elif val_obj and val_obj["edge"] < -3:
            edge_html = (f'<div style="font-size:.78rem;color:#f87171;margin-top:2px">'
                         f'%{val_obj["edge"]} düşük</div>')
        return (
            f'<div style="background:{bg};border:1px solid {border};border-radius:10px;'
            f'padding:10px 8px;text-align:center">'
            f'<div style="font-size:.78rem;color:#a8c4d8;text-transform:uppercase;'
            f'letter-spacing:.08em;margin-bottom:4px">{label}</div>'
            f'<div style="font-size:1.6rem;font-weight:800;color:{color};font-family:{mono}">{odd}</div>'
            f'<div style="font-size:.78rem;color:#2a4060;margin-top:4px">Piyasa %{imp_pct}</div>'
            f'<div style="font-size:.78rem;color:#a8c4d8">Model %{model_pct}</div>'
            f'{edge_html}'
            f'</div>'
        )

    h_bg = "#061d0f" if oa["fav"]=="home" else "#0a1628"
    a_bg = "#1a0505" if oa["fav"]=="away" else "#0a1628"
    x_bg = "#140e00" if oa["fav"]=="draw" else "#0a1628"

    box1 = oran_box(h[:14], oa["o1"], model_stats["p1"], imp["p1"], oa["v1"],
                    h_bg, "#1d4ed8", "#60a5fa")
    boxx = oran_box("Beraberlik", oa["ox"], model_stats["px"], imp["px"], oa["vx"],
                    x_bg, "#854d0e", "#fbbf24")
    box2 = oran_box(a[:14], oa["o2"], model_stats["p2"], imp["p2"], oa["v2"],
                    a_bg, "#991b1b", "#f87171")

    signals_html = ""
    for sig in oa["signals"]:
        signals_html += (f'<div style="font-size:.73rem;color:#c0cfe0;padding:6px 10px;'
                         f'margin:4px 0;background:#0a1628;border-left:3px solid #1e3a5f;'
                         f'border-radius:0 6px 6px 0">{sig}</div>')

    movement_html = ""
    for mv in oa["movement"]:
        movement_html += (f'<div style="font-size:.72rem;color:#94a3b8;padding:4px 10px;'
                          f'margin:3px 0;background:#060d1c;border-left:2px solid #2a4060;'
                          f'border-radius:0 4px 4px 0">{mv}</div>')

    vig_color = "#34d399" if imp["vig"] < 5 else "#fbbf24" if imp["vig"] < 8 else "#f87171"

    st.markdown(
        f'<div style="padding:1.2rem 1.8rem;border-bottom:1px solid #0a1e30">'
        f'<div class="dp-section-title">💰 ORAN ANALİZİ — Model vs Piyasa Karşılaştırması</div>'
        f'<div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin:10px 0">'
        f'{box1}{boxx}{box2}'
        f'</div>'
        f'<div style="display:flex;gap:12px;margin:8px 0;flex-wrap:wrap">'
        f'<span style="font-size:.72rem;background:#0a1628;border:1px solid #0f2a45;'
        f'border-radius:6px;padding:3px 10px;color:{risk_color}">⚡ Risk: {oa["risk_level"]}</span>'
        f'<span style="font-size:.72rem;background:#0a1628;border:1px solid #0f2a45;'
        f'border-radius:6px;padding:3px 10px;color:{vig_color}">Vig: %{imp["vig"]}</span>'
        f'<span style="font-size:.72rem;background:#0a1628;border:1px solid #0f2a45;'
        f'border-radius:6px;padding:3px 10px;color:#6b7280">Upset Riski: {oa["upset_risk"]}</span>'
        f'</div>'
        + (f'<div style="margin-top:8px">{signals_html}</div>' if signals_html else '')
        + (f'<div style="margin-top:6px">{movement_html}</div>' if movement_html else '')
        + f'</div>',
        unsafe_allow_html=True
    )

# ══════════════════════════════════════════════════════════════════
# GROQ — MAÇA ÖZEL PROMPT
# ══════════════════════════════════════════════════════════════════

def build_prompt(h, a, hf, af, h2h, hxg, axg, h_htxg, a_htxg,
                 stats, h_stand, a_stand, h_sc, a_sc, top_ms, top_ht,
                 odds_analysis=None):
    fv = lambda d,k,dv=0: d.get(k,dv) if d else dv
    hs = h_stand or {}; as_ = a_stand or {}

    chars = []
    diff = round(hxg - axg, 2)
    if diff > 0.6:    chars.append(f"EV_FAVORİ xG+{diff}")
    elif diff < -0.6: chars.append(f"DEP_FAVORİ xG+{abs(diff)}")
    else:             chars.append(f"DENGE xG={hxg}vs{axg}")
    hp=fv(hf,"pts5"); ap=fv(af,"pts5")
    if hp>=12: chars.append(f"{h}_SÜPER_FORM {hp}/15")
    elif hp<=4: chars.append(f"{h}_KÖTÜ_FORM {hp}/15")
    if ap>=12: chars.append(f"{a}_SÜPER_FORM {ap}/15")
    elif ap<=4: chars.append(f"{a}_KÖTÜ_FORM {ap}/15")
    if fv(hf,"st_pct",55)>=62: chars.append(f"{h}_2Y_AĞIR(%{fv(hf,'st_pct',55)})")
    if fv(af,"st_pct",55)>=62: chars.append(f"{a}_2Y_AĞIR(%{fv(af,'st_pct',55)})")
    if h2h.get("rev21_pct",0)>=25: chars.append(f"H2H_2/1_YÜKSEK=%{h2h['rev21_pct']}")
    if h2h.get("rev12_pct",0)>=25: chars.append(f"H2H_1/2_YÜKSEK=%{h2h['rev12_pct']}")
    if fv(hf,"cs",0)>=3: chars.append(f"{h}_SAĞLAM_DEF {fv(hf,'cs')}/{fv(hf,'n')}CS")
    if fv(af,"avg_gc",0)>=2.0: chars.append(f"{a}_ZAYIF_DEF {fv(af,'avg_gc')}yenen")
    if hs.get("position",10)>=16: chars.append(f"{h}_DÜŞME_ZONU sıra:{hs.get('position')}")
    if as_.get("position",10)>=16: chars.append(f"{a}_DÜŞME_ZONU sıra:{as_.get('position')}")

    h_sc_str = f"{h_sc.get('name','?')}({h_sc.get('goals',0)}g)" if h_sc else "Veri yok"
    a_sc_str = f"{a_sc.get('name','?')}({a_sc.get('goals',0)}g)" if a_sc else "Veri yok"

    oran_seg = odds_to_prompt_segment(odds_analysis, h, a) if odds_analysis else "Oran verisi girilmedi"

    iy_11 = next((round(v,1) for (hg,ag),v in top_ht if hg==1 and ag==1), 0)
    iy_10 = next((round(v,1) for (hg,ag),v in top_ht if hg==1 and ag==0), 0)
    iy_01 = next((round(v,1) for (hg,ag),v in top_ht if hg==0 and ag==1), 0)
    iy_00 = next((round(v,1) for (hg,ag),v in top_ht if hg==0 and ag==0), 0)
    iy_21 = next((round(v,1) for (hg,ag),v in top_ht if hg==2 and ag==1), 0)
    iy_12 = next((round(v,1) for (hg,ag),v in top_ht if hg==1 and ag==2), 0)
    iy_22 = next((round(v,1) for (hg,ag),v in top_ht if hg==2 and ag==2), 0)
    iy_20 = next((round(v,1) for (hg,ag),v in top_ht if hg==2 and ag==0), 0)
    iy_02 = next((round(v,1) for (hg,ag),v in top_ht if hg==0 and ag==2), 0)

    ms_10 = next((round(v,1) for (hg,ag),v in top_ms if hg==1 and ag==0), 0)
    ms_20 = next((round(v,1) for (hg,ag),v in top_ms if hg==2 and ag==0), 0)
    ms_21 = next((round(v,1) for (hg,ag),v in top_ms if hg==2 and ag==1), 0)
    ms_11 = next((round(v,1) for (hg,ag),v in top_ms if hg==1 and ag==1), 0)
    ms_01 = next((round(v,1) for (hg,ag),v in top_ms if hg==0 and ag==1), 0)
    ms_02 = next((round(v,1) for (hg,ag),v in top_ms if hg==0 and ag==2), 0)
    ms_12 = next((round(v,1) for (hg,ag),v in top_ms if hg==1 and ag==2), 0)
    ms_22 = next((round(v,1) for (hg,ag),v in top_ms if hg==2 and ag==2), 0)
    ms_30 = next((round(v,1) for (hg,ag),v in top_ms if hg==3 and ag==0), 0)
    ms_31 = next((round(v,1) for (hg,ag),v in top_ms if hg==3 and ag==1), 0)

    prompt = f"""Sen bir Profesyonel Betting Analyst + Pattern Engine olarak çalışıyorsun.
Türkçe yaz. Takım isimlerini her zaman kullan. Jenerik/genel cümleler yasak — her cümle bu maça özgü olmalı.
Veri yoksa "veri yetersiz" yaz. İstatistik ile öneri çelişmeyecek.

═══════════════════════════════════════
MAÇ VERİSİ (Ham Input)
═══════════════════════════════════════
KARAKTER: {" | ".join(chars)}
MAÇ: {h} (Ev) vs {a} (Deplasman)

{h} PUAN DURUMU: Sıra:{hs.get('position','?')} | {hs.get('won','?')}G-{hs.get('draw','?')}B-{hs.get('lost','?')}M | GolFarkı:{hs.get('goalDifference',0):+d} | Puan:{hs.get('points','?')}
{a} PUAN DURUMU: Sıra:{as_.get('position','?')} | {as_.get('won','?')}G-{as_.get('draw','?')}B-{as_.get('lost','?')}M | GolFarkı:{as_.get('goalDifference',0):+d} | Puan:{as_.get('points','?')}
GOLCÜLER: {h}→{h_sc_str} | {a}→{a_sc_str}

{h} FORM ({fv(hf,'n',0)} maç): {fv(hf,'form_str','?')} | Son5:{fv(hf,'pts5')}/15
  Gol Ort: {fv(hf,'avg_gf')} attı/{fv(hf,'avg_gc')} yedi | İç Saha: {fv(hf,'h_avg_gf')}/{fv(hf,'h_avg_gc')} ({fv(hf,'h_n')} maç)
  İY Gol: {fv(hf,'ht_avg_gf')} attı/{fv(hf,'ht_avg_gc')} yedi | 2Y Gol: {fv(hf,'st_avg_gf')} attı/{fv(hf,'st_avg_gc')} yedi
  Gol Zamanı: %{fv(hf,'ht_pct',45)} İlk Yarı / %{fv(hf,'st_pct',55)} İkinci Yarı
  KG VAR: {fv(hf,'btts')}/{fv(hf,'n')} | 2.5 Üst: {fv(hf,'o25')}/{fv(hf,'n')} | 3.5 Üst: {fv(hf,'o35')}/{fv(hf,'n')} | CS: {fv(hf,'cs')}/{fv(hf,'n')}
  Son MS Skorları: {" ".join((hf.get('ms_scores',[]) if hf else [])[:5])}
  Son İY Skorları: {" ".join((hf.get('ht_scores',[]) if hf else [])[:5])}
  Seri: {fv(hf,'streak','?')}

{a} FORM ({fv(af,'n',0)} maç): {fv(af,'form_str','?')} | Son5:{fv(af,'pts5')}/15
  Gol Ort: {fv(af,'avg_gf')} attı/{fv(af,'avg_gc')} yedi | Deplasman: {fv(af,'a_avg_gf')}/{fv(af,'a_avg_gc')} ({fv(af,'a_n')} maç)
  İY Gol: {fv(af,'ht_avg_gf')} attı/{fv(af,'ht_avg_gc')} yedi | 2Y Gol: {fv(af,'st_avg_gf')} attı/{fv(af,'st_avg_gc')} yedi
  Gol Zamanı: %{fv(af,'ht_pct',45)} İlk Yarı / %{fv(af,'st_pct',55)} İkinci Yarı
  KG VAR: {fv(af,'btts')}/{fv(af,'n')} | 2.5 Üst: {fv(af,'o25')}/{fv(af,'n')} | 3.5 Üst: {fv(af,'o35')}/{fv(af,'n')} | CS: {fv(af,'cs')}/{fv(af,'n')}
  Son MS Skorları: {" ".join((af.get('ms_scores',[]) if af else [])[:5])}
  Son İY Skorları: {" ".join((af.get('ht_scores',[]) if af else [])[:5])}
  Seri: {fv(af,'streak','?')}

H2H ({h2h.get('n',0)} maç): {h} {h2h.get('hw',0)}G-{h2h.get('dr',0)}B-{h2h.get('aw',0)}M
  İY Sonuçları: {h} {h2h.get('ht_hw',0)}G-{h2h.get('ht_dr',0)}B-{h2h.get('ht_aw',0)}M
  H2H MS Skorları: {" ".join(h2h.get('ms_scores',[])[:5])}
  H2H İY Skorları: {" ".join(h2h.get('ht_scores',[])[:5])}
  Gol/Maç: {h2h.get('avg_goals',0)} | 2.5 Üst: %{h2h.get('o25_pct',0)} | KG VAR: %{h2h.get('btts_pct',0)}
  DÖNÜŞ → 2/1: {h2h.get('rev21',0)}/{h2h.get('n',0)} maç (%{h2h.get('rev21_pct',0)}) | 1/2: {h2h.get('rev12',0)}/{h2h.get('n',0)} maç (%{h2h.get('rev12_pct',0)})
  X→1: {h2h.get('revx1',0)}/{h2h.get('n',0)} (%{h2h.get('revx1_pct',0)}) | X→2: {h2h.get('revx2',0)}/{h2h.get('n',0)} (%{h2h.get('revx2_pct',0)})

{oran_seg}

POISSON MODEL:
  xG: {h}={hxg}(İY:{h_htxg}) | {a}={axg}(İY:{a_htxg})
  MS Olasılık: 1=%{stats['p1']} X=%{stats['px']} 2=%{stats['p2']}
  İY Olasılık: 1=%{stats['iy1']} X=%{stats['iyx']} 2=%{stats['iy2']}
  Model Dönüş: 2/1=%{stats['rev21']}% | 1/2=%{stats['rev12']}%
  MS KG VAR=%{stats['kg']}% | MS KG YOK=%{stats['kgy']}% | İY KG VAR=%{stats.get('ht_kg', 0)}% | İY KG YOK=%{stats.get('ht_kgy', 0)}% | 2.5Üst=%{stats['u25']}% | 2.5Alt=%{stats['alt25']}% | 3.5Üst=%{stats['u35']}% | 4.5Üst=%{stats['u45']}% | 6+Gol=%{stats['u6']}%
  GOL MARKETLERİ: 2.5 ÜST=%{stats['u25']} | 3.5 ÜST=%{stats['u35']} | 4.5 ÜST=%{stats['u45']} | 6+ GOL=%{stats['u6']}
  Gol marketi önerisi yaparken olasılıkları karşılaştır; en yüksek olasılığa sahip marketi otomatik olarak değil, oran/değer ve maç verileriyle birlikte değerlendir.
  Top İY/MS Kombolar: {" ".join(f"{k}={round(v,1)}%" for k,v in stats['combos'][:6])}

İY SKOR OLASILIKLARI (Poisson):
  0-0=%{iy_00}% | 1-0=%{iy_10}% | 0-1=%{iy_01}% | 1-1=%{iy_11}%
  2-0=%{iy_20}% | 0-2=%{iy_02}% | 2-1=%{iy_21}% | 1-2=%{iy_12}% | 2-2=%{iy_22}%

MS SKOR OLASILIKLARI (Poisson):
  1-0=%{ms_10}% | 2-0=%{ms_20}% | 2-1=%{ms_21}% | 1-1=%{ms_11}%
  0-1=%{ms_01}% | 0-2=%{ms_02}% | 1-2=%{ms_12}% | 2-2=%{ms_22}%
  3-0=%{ms_30}% | 3-1=%{ms_31}%
  Top5 MS: {" ".join(f"{hg}-{ag}(%{round(v,1)})" for(hg,ag),v in top_ms[:5])}
  Top4 İY: {" ".join(f"{hg}-{ag}(%{round(v,1)})" for(hg,ag),v in top_ht[:4])}

═══════════════════════════════════════
ANALİZ FORMATI — AYNEN BU YAPIDA YAZ
═══════════════════════════════════════

### 🔍 1. Genel Maç Analizi
[{h} ve {a} form durumu karşılaştırması, xG farkı, savunma/hücum zayıf noktaları. 3-4 cümle, tamamen bu maça özgü.]

### ⏱️ 2. İlk Yarı (İY) Analizi
İY Gol Ort: {h}={fv(hf,'ht_avg_gf',0)} | {a}={fv(af,'ht_avg_gf',0)}
İY xG: {h}={h_htxg} | {a}={a_htxg}
İY 0.5 Üst ihtimali: %[hesapla = 100 - iy_00 yuvarla]
İY 1.5 Üst ihtimali: %{stats['ht_o15']}
İY 2.5 Üst ihtimali: %{stats['ht_o25']}
İY 1-1 ihtimali: %{iy_11}
KRİTİK SKOR ANALİZİ:
  → İY 2-1 (%{iy_21}): [bu skor çıkarsa ne anlama gelir, dönüş sinyali mi?]
  → İY 1-2 (%{iy_12}): [bu skor çıkarsa ne anlama gelir, dönüş sinyali mi?]
  → İY 2-2 (%{iy_22}): [yüksek varyans durumu — analiz et]
Erken Gol Riski: [{h} ve {a}'nın 0-15 dk gol üretimi forma göre yorumla]
[İY genel yorumu — 2-3 cümle]

### 🔁 3. 2/1 – 1/2 Dönüş Analizi
**2/1 Dönüş** ({a} öne geçip {h} döner):
  H2H Geçmiş: %{h2h.get('rev21_pct',0)} ({h2h.get('rev21',0)}/{h2h.get('n',0)} maç)
  Model Olasılık: %{stats['rev21']}
  {h} 2Y Gol Yükü: %{fv(hf,'st_pct',55)} | {a} 2Y Savunma: {fv(af,'st_avg_gc',0)} yenilen/maç
  Oran Pattern Etkisi: [oran yapısı bu dönüşü destekliyor mu?]
  NET Değerlendirme: [gerçekçi mi, hangi koşulda olur?]

**1/2 Dönüş** ({h} öne geçip {a} döner):
  H2H Geçmiş: %{h2h.get('rev12_pct',0)} ({h2h.get('rev12',0)}/{h2h.get('n',0)} maç)
  Model Olasılık: %{stats['rev12']}
  {a} 2Y Gol Yükü: %{fv(af,'st_pct',55)} | {h} 2Y Savunma: {fv(hf,'st_avg_gc',0)} yenilen/maç
  Oran Pattern Etkisi: [oran yapısı bu dönüşü destekliyor mu?]
  NET Değerlendirme: [gerçekçi mi, hangi koşulda olur?]

### 🎯 4. Skor Olasılık Dağılımı
**İY En Olası 3 Skor:**
1. [skor] %[pct] — [bu maça özgü kısa gerekçe]
2. [skor] %[pct] — [gerekçe]
3. [skor] %[pct] — [gerekçe]

**MS En Olası 5 Skor:**
1. [skor] %[pct] — [xG + form bazlı gerekçe]
2. [skor] %[pct] — [gerekçe]
3. [skor] %[pct] — [gerekçe]
4. [skor] %[pct] — [gerekçe]
5. [skor] %[pct] — [gerekçe]

Beklenen Gol: {h} xG={hxg} | {a} xG={axg} | Toplam={round(hxg+axg,2)}

### 📊 5. Oran Analizi ve İstatistiksel Destek
Açılış Oranı: 1={odds_analysis.get('o1','?') if odds_analysis else '?'} X={odds_analysis.get('ox','?') if odds_analysis else '?'} 2={odds_analysis.get('o2','?') if odds_analysis else '?'}
Implied Probability: 1=%{odds_analysis['imp']['p1'] if odds_analysis else '?'} X=%{odds_analysis['imp']['px'] if odds_analysis else '?'} 2=%{odds_analysis['imp']['p2'] if odds_analysis else '?'}
Vig (bookmaker marjı): %{odds_analysis['imp']['vig'] if odds_analysis else '?'}
Model vs Piyasa Farkı: 1=+%{round(stats['p1']-(odds_analysis['imp']['p1'] if odds_analysis else stats['p1']),1)} X=+%{round(stats['px']-(odds_analysis['imp']['px'] if odds_analysis else stats['px']),1)} 2=+%{round(stats['p2']-(odds_analysis['imp']['p2'] if odds_analysis else stats['p2']),1)}
Risk Seviyesi: {odds_analysis.get('risk_level','?') if odds_analysis else 'Veri yok'}
Market Bias: [piyasa hangi sonucu fazla/az fiyatlamış? Model-piyasa farkına göre yorum yap]
Value Fırsatı: [en yüksek edge hangi tarafta? Açıkça belirt]
Bu Oran Aralığında Tarihsel Örüntü: [benzer oran yapılı maçlarda ne tür sonuçlar çıkmış? H2H + form verisine dayandır]

### 🧩 6. Tahmin Sonuçları
BANKO: [tahmin] — %[veri uyumu, min 75%] — [istatistiksel gerekçe, en az 2 veri noktası]
ORTA: [tahmin] — %[55-75 arası] — [gerekçe]
SÜRPRİZ: [yüksek varyans veya <55% tahmin] — [neden riskli?]
SKOR ÖNERİSİ: İY [X-Y] + MS [X-Y] — [tutarlı gerekçe, skor dağılımıyla çelişmemeli]

### 📌 7. Profesyonel Son Yorum
[Analizin 3-4 cümlelik kısa özeti. Maç tipi (defensif mi, açık mı, dönüş riski var mı?), en önemli 2 faktör, genel betting notu. Takım isimlerini kullan.]"""

    return prompt

def groq_call(prompt, retries=4):
    import json as _json
    if not GROQ_KEY:
        return ("⚠️ Groq AI analizi kullanılamıyor: GROQ_KEY yapılandırılmamış. "
                "Maçın istatistiksel ve Poisson tabanlı tahminleri ayrı olarak kullanılabilir.")
    for attempt in range(retries):
        try:
            r = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization":f"Bearer {GROQ_KEY}","Content-Type":"application/json"},
                json={"model":groq_model,
                      "messages":[{"role":"user","content":prompt}],
                      "temperature":0.2,
                      "max_tokens":3500},
                timeout=120)

            if r.status_code == 429:
                retry_after = r.headers.get("retry-after") or r.headers.get("Retry-After")
                try:
                    wait = int(float(retry_after)) + 2 if retry_after else 20 + attempt * 15
                except:
                    wait = 20 + attempt * 15
                wait = min(wait, 60)
                ph = st.empty()
                for remaining in range(wait, 0, -1):
                    ph.warning(f"⏳ Rate limit — {remaining}sn bekleniyor... (deneme {attempt+1}/{retries})")
                    time.sleep(1)
                ph.empty()
                continue

            if r.status_code == 413:
                prompt = prompt[:int(len(prompt)*0.75)]
                continue

            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]

        except requests.exceptions.HTTPError as e:
            if attempt < retries - 1:
                time.sleep(15)
                continue
            return f"❌ Groq Hatası: {e}"
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(8)
                continue
            return f"❌ Groq Hatası: {e}"
    return "❌ Groq rate limit aşıldı. 2-3 dakika bekleyip tekrar dene."

# ══════════════════════════════════════════════════════════════════
# ANALİZ PARSE
# ══════════════════════════════════════════════════════════════════

def parse_analysis(text):
    import re

    parts = re.split(r'###\s*(?:[^\d]*)?\d+[.)]\s*', text)
    hdrs  = re.findall(r'###\s*(?:[^\d]*)?\d+[.)]\s*(.+)', text)
    secs  = {}
    for hdr, content in zip(hdrs, parts[1:]):
        key = hdr.strip().upper()
        key_clean = re.sub(r'[^\w\s]', ' ', key).strip()
        secs[key_clean] = content.strip()

    scenarios = []
    for k, v in secs.items():
        if any(x in k for x in ["SENARYO", "DÖNÜ", "DONUS", "2 1", "1 2"]):
            for line in v.split("\n"):
                line = line.strip()
                if not line: continue
                m = re.search(r'İY\s*(\d-\d).*?2Y\s*(\d-\d).*?MS\s*(\d-\d).*?%\s*(\d+\.?\d*)', line, re.I)
                if m:
                    scenarios.append({
                        "iy": m.group(1), "2y": m.group(2),
                        "ms": m.group(3), "pct": m.group(4),
                        "desc": line
                    })

    preds = {}
    for k, v in secs.items():
        if any(x in k for x in ["TAHMİN", "TAHMIN", "TAVSİYE", "TAVSIYE", "SONUÇ", "SONUC"]):
            for line in v.split("\n"):
                line_up = line.strip().upper()
                for tag in ["BANKO", "ORTA", "SÜRPRİZ", "SURPRIZ", "RİSKLİ", "RISKLI", "SKOR"]:
                    tag_norm = tag.replace("İ","I").replace("Ş","S").replace("Ü","U").replace("Ö","O")
                    line_norm = line_up.replace("İ","I").replace("Ş","S").replace("Ü","U").replace("Ö","O")
                    if line_norm.startswith(tag_norm):
                        key_out = "SKOR" if "SKOR" in tag else tag_norm[:5]
                        preds[key_out] = line.split(":", 1)[-1].strip()

    def parse_score_list(section_text):
        items = []
        for line in section_text.split("\n"):
            line = line.strip()
            if not line: continue
            m = re.search(r"(\d-\d)\s*%?(\d+\.?\d*)[%\s]*[—–\-]?\s*(.*)", line)
            if m:
                items.append({"score": m.group(1), "pct": m.group(2), "why": m.group(3).strip()})
        return items

    iy_special = []
    ms_special = []
    for k, v in secs.items():
        k_norm = k.replace("İ","I").replace("Ş","S").replace("Ü","U").replace("Ö","O")
        if any(x in k_norm for x in ["SKOR OLASILIK", "SKOR DAGILIM", "ILK YARI OZEL", "IY OZEL"]):
            iy_block = re.search(r'IY.*?(?=MS|$)', v, re.S | re.I)
            ms_block = re.search(r'MS.*', v, re.S | re.I)
            if iy_block: iy_special = parse_score_list(iy_block.group())
            if ms_block: ms_special = parse_score_list(ms_block.group())

    return secs, scenarios, preds, iy_special, ms_special

def render_live_match(m, live_stats, lp, analysis_text, hf, af, h2h):
    h      = m["homeTeam"]["name"]
    a      = m["awayTeam"]["name"]
    h_sc   = m.get("score",{}).get("fullTime",{}).get("home") or 0
    a_sc   = m.get("score",{}).get("fullTime",{}).get("away") or 0
    ht_h   = m.get("score",{}).get("halfTime",{}).get("home") or 0
    ht_a   = m.get("score",{}).get("halfTime",{}).get("away") or 0
    minute = calc_live_minute(m)
    is_ht  = lp.get("is_first_half", _safe_minute(minute) <= 45)
    ht_rem = lp.get("ht_remaining_min", 0)
    ms_rem = lp.get("remaining_min", 0)
    fv     = lambda d,k,dv=0: d.get(k,dv) if d else dv

    phase = f"1. Yarı — {ht_rem}dk kaldı" if is_ht and ht_rem > 0 else ("Devre Arası" if is_ht else f"2. Yarı — {ms_rem}dk kaldı")
    st.markdown(
        f'<div class="live-header">'
        f'<div class="live-dot"></div>'
        f'<span class="live-badge">CANLI</span>'
        f'<span class="live-title">{h} <b style="color:#d0dce8"> vs </b>{a}'
        f' &nbsp;·&nbsp; <span style="color:#9ab2c8;font-size:.78rem">{phase}</span></span>'
        f'<span class="live-minute">{minute}\'</span>'
        f'</div>', unsafe_allow_html=True
    )

    events_h = events_a = ""
    home_id = m.get("homeTeam",{}).get("id")
    for ev in m.get("goals", []):
        team_id = ev.get("team",{}).get("id")
        scorer  = ev.get("scorer",{}).get("name") or ev.get("scorer",{}).get("shortName","?")
        scorer_short = scorer.split()[-1] if scorer else "?"
        mi      = ev.get("minute","?")
        inj     = ev.get("injuryTime")
        mi_str  = f"{mi}+{inj}" if inj else str(mi)
        line    = f"⚽ {scorer_short} {mi_str}' "
        if team_id == home_id:
            events_h += line
        else:
            events_a += line
    
    goal_h_count = sum(1 for ev in m.get("goals",[]) if ev.get("team",{}).get("id") == home_id)
    goal_a_count = len(m.get("goals",[])) - goal_h_count
    if goal_h_count != h_sc or goal_a_count != a_sc:
        if h_sc > 0 and not events_h:
            events_h = "⚽ " * h_sc
        if a_sc > 0 and not events_a:
            events_a = "⚽ " * a_sc

    st.markdown(f"""
<div class="live-score-wrap">
  <div class="live-score-row">
    <div class="ls-team">
      <div class="lst-name home">{h}</div>
      <div class="lst-events">{events_h or '–'}</div>
    </div>
    <div class="ls-score">
      <div class="lss-main">{h_sc} – {a_sc}</div>
      <div class="lss-ht">{"İY devam" if is_ht else f"İY: {ht_h}–{ht_a}"}</div>
    </div>
    <div class="ls-team">
      <div class="lst-name away">{a}</div>
      <div class="lst-events">{events_a or '–'}</div>
    </div>
  </div>
""", unsafe_allow_html=True)

    stats_display = [
        ("Top Kontrolü",  f"%{int(live_stats['possession_h'])}",  f"%{int(live_stats['possession_a'])}",   live_stats['possession_h'],  live_stats['possession_a']),
        ("Şut/İsabetli",  f"{int(live_stats['shots_h'])}/{int(live_stats['shots_on_h'])}",
                          f"{int(live_stats['shots_on_a'])}/{int(live_stats['shots_a'])}",
                          live_stats['shots_h'],  live_stats['shots_a']),
        ("Teh. Atak",     str(int(live_stats['dangerous_h'])),     str(int(live_stats['dangerous_a'])),     live_stats['dangerous_h'],   live_stats['dangerous_a']),
        ("Korner",        str(int(live_stats['corners_h'])),        str(int(live_stats['corners_a'])),        live_stats['corners_h'],     live_stats['corners_a']),
        ("xG",            f"{live_stats['xg_h']:.2f}",             f"{live_stats['xg_a']:.2f}",             live_stats['xg_h']*10,       live_stats['xg_a']*10),
        ("Sarı Kart",     str(int(live_stats['yellow_h'])),         str(int(live_stats['yellow_a'])),         live_stats['yellow_h'],      live_stats['yellow_a']),
    ]
    stat_html = '<div style="padding:.5rem 0">'
    for lbl, hv, av, hw, aw in stats_display:
        total = max(hw + aw, 0.01)
        h_w   = round(hw / total * 100)
        stat_html += (
            f'<div class="stat-bar-row">'
            f'<div class="sbr-val home">{hv}</div>'
            f'<div class="sbr-bars" style="justify-content:flex-end">'
            f'<div class="sbr-bar-h" style="width:{h_w}%;max-width:100%"></div></div>'
            f'<div class="sbr-label">{lbl}</div>'
            f'<div class="sbr-bars">'
            f'<div class="sbr-bar-a" style="width:{100-h_w}%;max-width:100%"></div></div>'
            f'<div class="sbr-val away">{av}</div>'
            f'</div>'
        )

    mom = lp.get("momentum_h", 50)
    stat_html += f"""
<div class="momentum-wrap">
  <div style="font-size:.78rem;color:#9ab2c8;text-transform:uppercase;letter-spacing:.1em;margin-bottom:4px">
    Momentum &nbsp;<span style="color:#4c9eff">{h[:12]}</span> ← → <span style="color:#ff7070">{a[:12]}</span>
  </div>
  <div class="mom-bar-track">
    <div class="mom-bar-fill" style="width:{mom}%;background:linear-gradient(90deg,#1d4ed8,#4c9eff)"></div>
  </div>
  <div class="mom-labels"><span>{mom}%</span><span>{100-mom}%</span></div>
</div>"""
    stat_html += '</div>'
    st.markdown(stat_html + '</div>', unsafe_allow_html=True)

    if is_ht and ht_rem > 0:
        st.markdown(f"""
<div style="background:#09101e;border:2px solid #1d4ed8;border-radius:10px;
padding:.9rem 1.4rem;margin-bottom:.7rem">
  <div style="font-size:.78rem;font-weight:700;letter-spacing:.13em;text-transform:uppercase;
  color:#4c9eff;margin-bottom:8px;padding-bottom:4px;border-bottom:1px solid #1c2e44">
  ⏱ İLK YARI — {ht_rem} dakika kaldı &nbsp;·&nbsp; Mevcut: {h_sc}–{a_sc}</div>
  <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-bottom:6px">
    {_prob_box("İY 0.5 ÜST", lp.get('ht_o5', 0))}
    {_prob_box("İY 0.5 ALT", lp.get('ht_u5', 0))}
    {_prob_box("İY 1.5 ÜST", lp.get('ht_o15', 0))}
    {_prob_box("İY KG VAR",  lp.get('ht_kg_var', 0))}
  </div>
  <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:6px">
    {_prob_box("Snrk İY Gol EV",  lp.get('ht_next_h', 0))}
    {_prob_box("Snrk İY Gol DEP", lp.get('ht_next_a', 0))}
    {_prob_box("Bkl.İY Gol", lp.get('expected_ht', 0), is_xg=True)}
  </div>
  <div style="margin-top:8px;font-size:.78rem;color:#9ab2c8">
    Tarihsel → {h}: İY ort <b style="color:#4c9eff">{fv(hf,'ht_avg_gf',0)}</b> gol &nbsp;|&nbsp;
    {a}: İY ort <b style="color:#ff7070">{fv(af,'ht_avg_gf',0)}</b> gol &nbsp;|&nbsp;
    H2H İY: {h2h.get('ht_hw',0)}G–{h2h.get('ht_dr',0)}B–{h2h.get('ht_aw',0)}M
  </div>
</div>
""", unsafe_allow_html=True)
    else:
        ht_winner = f"{h} önde" if ht_h > ht_a else (f"{a} önde" if ht_a > ht_h else "Berabere")
        st.markdown(f"""
<div style="background:#09101e;border:1px solid #1c2e44;border-radius:8px;
padding:.7rem 1.2rem;margin-bottom:.7rem;display:flex;align-items:center;gap:12px">
  <div style="font-size:.78rem;font-weight:700;color:#9ab2c8;text-transform:uppercase;letter-spacing:.1em">İY Sonucu</div>
  <div style="font-size:1.1rem;font-weight:800;color:#d0dce8;font-family:JetBrains Mono,monospace">{ht_h}–{ht_a}</div>
  <div style="font-size:.78rem;color:#9ab2c8">{ht_winner}</div>
  <div style="margin-left:auto;font-size:.78rem;color:#9ab2c8">
    2. Yarı için → {h}: 2Y ort <b style="color:#4c9eff">{fv(hf,'st_avg_gf',0)}</b> &nbsp;|&nbsp;
    {a}: 2Y ort <b style="color:#ff7070">{fv(af,'st_avg_gf',0)}</b>
  </div>
</div>
""", unsafe_allow_html=True)

    st.markdown(f"""
<div style="background:#09101e;border:1px solid #1c2e44;border-radius:10px;
padding:.9rem 1.4rem;margin-bottom:.7rem">
  <div style="font-size:.78rem;font-weight:700;letter-spacing:.13em;text-transform:uppercase;
  color:#9ab2c8;margin-bottom:8px;padding-bottom:4px;border-bottom:1px solid #1c2e44">
  🏁 MAÇ SONU — {ms_rem} dakika kaldı &nbsp;·&nbsp; Bklenen ek gol: {lp.get('expected_remaining',0)}</div>
  <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-bottom:6px">
    {_prob_box("Snrk Gol EV",  lp.get('p_next_h',0))}
    {_prob_box("Snrk Gol DEP", lp.get('p_next_a',0))}
    {_prob_box("KG VAR",       lp.get('p_kg_var',0))}
    {_prob_box("2.5 ÜST",      lp.get('o25',0))}
  </div>
  <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:6px">
    {_prob_box("2.5 ALT", lp.get('u25',0))}
    {_prob_box("1.5 ÜST", lp.get('o15',0))}
    {_prob_box("3.5 ÜST", lp.get('o35',0))}
    {_prob_box("3.5 ALT", lp.get('u35',0))}
  </div>
</div>
""", unsafe_allow_html=True)

    if analysis_text:
        import re as _re

        durum = _extract_section(analysis_text, "CANLI DURUM")
        iy_analiz = _extract_section(analysis_text, "İLK YARI")
        ms_analiz = _extract_section(analysis_text, "MAÇ SONU")
        all_recs = _parse_goal_bets(analysis_text)
        iy_recs = _parse_iy_bets(analysis_text)
        bekle_txt = _extract_bekle_gec(analysis_text)

        if durum:
            st.markdown(f"""
<div style="background:#0d1829;border:1px solid #1c2e44;border-radius:8px;
padding:.75rem 1.1rem;margin-bottom:.6rem">
  <div style="font-size:.78rem;font-weight:700;letter-spacing:.12em;text-transform:uppercase;
  color:#9ab2c8;margin-bottom:5px">📊 Canlı Durum</div>
  <div style="font-size:.76rem;color:#7a9ab8;line-height:1.75">{durum}</div>
</div>""", unsafe_allow_html=True)

        if iy_analiz:
            st.markdown(f"""
<div style="background:#060f20;border:1px solid #1d4ed8;border-radius:8px;
padding:.75rem 1.1rem;margin-bottom:.6rem">
  <div style="font-size:.78rem;font-weight:700;letter-spacing:.12em;text-transform:uppercase;
  color:#4c9eff;margin-bottom:5px">⏱ İlk Yarı Analizi</div>
  <div style="font-size:.76rem;color:#7a9ab8;line-height:1.75">{iy_analiz}</div>
</div>""", unsafe_allow_html=True)

        if iy_recs:
            st.markdown('<div style="font-size:.78rem;font-weight:700;letter-spacing:.12em;'
                       'text-transform:uppercase;color:#4c9eff;margin-bottom:5px">⏱ İY Bahis Tavsiyeleri</div>',
                       unsafe_allow_html=True)
            cols = st.columns(len(iy_recs))
            for rec, col in zip(iy_recs, cols):
                conf = rec.get("confidence","ORTA").upper()
                cls  = "strong" if "YÜKSEK" in conf else ("medium" if "ORTA" in conf else "risky")
                with col:
                    st.markdown(f"""
<div class="goal-rec-box {cls}" style="border-color:#1d4ed8">
  <div class="grb-label" style="color:#4c9eff">{'🔒 İY BANKO' if 'YÜKSEK' in conf else '⚡ İY ORTA'}</div>
  <div class="grb-bet">{rec.get('market','?')}</div>
  <div class="grb-why">{rec.get('why','')[:80]}</div>
  <div class="grb-conf" style="color:#4c9eff">{conf}</div>
</div>""", unsafe_allow_html=True)

        if all_recs:
            st.markdown('<div style="font-size:.78rem;font-weight:700;letter-spacing:.12em;'
                       'text-transform:uppercase;color:#9ab2c8;margin:.6rem 0 5px">🏁 MS Bahis Tavsiyeleri</div>',
                       unsafe_allow_html=True)
            cols = st.columns(len(all_recs))
            for rec, col in zip(all_recs, cols):
                conf = rec.get("confidence","ORTA").upper()
                cls  = "strong" if "YÜKSEK" in conf else ("medium" if "ORTA" in conf else "risky")
                with col:
                    st.markdown(f"""
<div class="goal-rec-box {cls}">
  <div class="grb-label">{'🔒 BANKO' if 'YÜKSEK' in conf else ('⚡ ORTA' if 'ORTA' in conf else '💎 RİSKLİ')}</div>
  <div class="grb-bet">{rec.get('market','?')}</div>
  <div class="grb-why">{rec.get('why','')[:80]}</div>
  <div class="grb-conf">{conf}</div>
</div>""", unsafe_allow_html=True)

        if bekle_txt:
            simdi_al_txt, gecme_txt = bekle_txt
            parts_html = ""
            if simdi_al_txt:
                parts_html += f'<div style="background:#04180a;border:1px solid #166534;border-radius:7px;padding:.5rem .9rem;font-size:.72rem;color:#3ecf7a">✅ <b>Şimdi Al:</b> {simdi_al_txt}</div>'
            if gecme_txt:
                parts_html += f'<div style="background:#120e00;border:1px solid #b45309;border-radius:7px;padding:.5rem .9rem;font-size:.72rem;color:#f5a623">🚫 <b>Geçme:</b> {gecme_txt}</div>'
            if parts_html:
                st.markdown(f'<div style="display:grid;grid-template-columns:1fr 1fr;gap:7px;margin-top:.5rem">{parts_html}</div>', unsafe_allow_html=True)

def _prob_box(label, val, is_xg=False):
    if is_xg:
        color   = "#4c9eff"
        display = f"{float(val):.2f}"
        sub     = "beklenen"
    else:
        v       = float(val)
        color   = "#3ecf7a" if v >= 65 else ("#f5a623" if v >= 40 else "#ff7070")
        display = f"%{v:.0f}"
        sub     = ""
    return (f'<div style="background:#111f35;border:1px solid #1c2e44;border-radius:6px;'
            f'padding:7px 4px;text-align:center">'
            f'<div style="font-size:.78rem;color:#9ab2c8;text-transform:uppercase;'
            f'letter-spacing:.07em;margin-bottom:2px">{label}</div>'
            f'<div style="font-size:1.05rem;font-weight:800;color:{color};'
            f'font-family:JetBrains Mono,monospace">{display}</div>'
            + (f'<div style="font-size:.78rem;color:#9ab2c8">{sub}</div>' if sub else '')
            + '</div>')

def _parse_goal_bets(text):
    import re as _re
    recs = []
    for line in text.splitlines():
        m = _re.match(r'GOL_BAHSI_\d+\s*:\s*(.+?)\s*—\s*(.+?)\s*—\s*GÜVENİLİRLİK\s*:\s*(\w+)', line.strip(), _re.I)
        if m:
            recs.append({"market": m.group(1).strip(), "why": m.group(2).strip(), "confidence": m.group(3).strip()})
    return recs[:3]

def _parse_iy_bets(text):
    import re as _re
    recs = []
    for line in text.splitlines():
        m = _re.match(r'IY_BAHSI_\d+\s*:\s*(.+?)\s*—\s*(.+?)\s*—\s*GÜVENİLİRLİK\s*:\s*(\w+)', line.strip(), _re.I)
        if m and "tamamlandı" not in m.group(1).lower():
            recs.append({"market": m.group(1).strip(), "why": m.group(2).strip(), "confidence": m.group(3).strip()})
    return recs[:2]

def _extract_section(text, keyword):
    import re as _re
    m = _re.search(rf'###\s*\d*\.?\s*{keyword}.*?\n(.*?)(?=###|\Z)', text, _re.S | _re.I)
    if m:
        content = m.group(1).strip()
        content = _re.sub(r'(GOL_BAHSI|IY_BAHSI)_\d+.*', '', content).strip()
        return content[:350]
    return ""

def _extract_bekle_gec(text):
    import re as _re
    simdi_al = gecme = ""
    sec_m = _re.search(r'###\s*5\..*?\n(.*?)(?=###|\Z)', text, _re.S | _re.I)
    block = sec_m.group(1) if sec_m else text
    for line in block.splitlines():
        ls = line.strip()
        if _re.match(r'(ŞIMDI_AL|SIMDI_AL|ŞİMDİ_AL)', ls, _re.I):
            simdi_al = ls.split(":",1)[-1].strip()[:200]
        elif _re.match(r'GEÇME|GECME', ls, _re.I):
            gecme    = ls.split(":",1)[-1].strip()[:150]
    return (simdi_al, gecme) if (simdi_al or gecme) else None

def _extract_simdi_al(text):
    import re as _re
    m = _re.search(r'(ŞIMDI_AL|SIMDI_AL|ŞİMDİ_AL)\s*:\s*(.+?)(?:\n|$)', text, _re.I)
    if m:
        full = m.group(2).strip()
        parts = full.split("—")
        return {"market": parts[0].strip(), "why": parts[1].strip() if len(parts) > 1 else ""}
    return None

def auto_best_bet(lp, h_name, a_name, h_score, a_score, hf=None, af=None, league_code=None):
    fv = lambda d, k, dv=0: d.get(k, dv) if d else dv
    is_ht      = lp.get("is_first_half", False)
    ht_rem     = lp.get("ht_remaining_min", 0)
    ms_rem     = lp.get("remaining_min", 90)
    league_avg = lp.get("league_avg", 2.70)
    low        = league_avg < 2.65

    cands = []
    def add(mkt, prob, why, pri):
        cands.append({"market": mkt, "prob": float(prob), "why": why, "priority": pri})

    up = 5 if low else 0
    dn = 5 if low else 0

    pnh = lp.get("p_next_h", 0)
    if pnh >= 70:
        add(f"{h_name} Gol Atar (0.5 Üst)", pnh, f"ev baskısı %{pnh}", 1)

    pna = lp.get("p_next_a", 0)
    if pna >= 70:
        add(f"{a_name} Gol Atar (0.5 Üst)", pna, f"dep atağı %{pna}", 2)

    if is_ht and ht_rem >= 5:
        v = lp.get("ht_o5", 0)
        if v >= 62 - dn:
            add("İY 0.5 Üst", v, f"İY gol gelir {ht_rem}dk kaldı %{v}", 3)

    v = lp.get("o15", 0)
    if v >= 65 - dn:
        add("MS 1.5 Üst", v, f"2+ gol bekleniyor %{v}", 4)

    if h_score + a_score == 0:
        v = lp.get("p_next_goal", 0)
        if v >= 80:
            add("MS 0.5 Üst (İlk Gol)", v, f"henüz gol yok beklenti %{v}", 5)

    v = lp.get("o25", 0)
    if v >= 65 - dn:
        add("MS 2.5 Üst", v, f"3+ gol bekleniyor %{v}", 6)

    if is_ht and ht_rem >= 8:
        v = lp.get("ht_o15", 0)
        if v >= 60 - dn:
            add("İY 1.5 Üst", v, f"İY 2+ gol %{v}", 7)

    if is_ht and ht_rem >= 10:
        v = lp.get("ht_o25", 0)
        if v >= 55 - dn:
            add("İY 2.5 Üst", v, f"İY 3+ gol %{v}", 7.5)

    v = lp.get("u25", 0)
    if v >= 65 + up and ms_rem <= 55:
        add("MS 2.5 Alt", v, f"düşük gol beklentisi %{v}", 8)

    if is_ht and ht_rem <= 10 and h_score + a_score == 0 and low:
        v = lp.get("ht_u5", 0)
        if v >= 58:
            add("İY 0.5 Alt", v, f"az kaldı golsüz %{v}", 9)

    v = lp.get("p_kg_var", 0)
    if v >= 70:
        add("KG VAR", v, f"her iki takım gol atar %{v}", 10)

    if is_ht and ht_rem >= 6:
        v = lp.get("ht_kg_var", 0)
        if v >= 62:
            add("İY KG VAR", v, f"İY her iki takım %{v}", 11)

    if not cands:
        return None

    meaningful = [c for c in cands if 52 <= c["prob"] <= 94]
    if not meaningful:
        meaningful = [c for c in cands if c["prob"] < 99]
    if not meaningful:
        return None

    meaningful.sort(key=lambda x: (-x["prob"], x["priority"]))
    return meaningful[0]

def _get_all_bets(lp, h_name, a_name, h_score, a_score, hf=None, af=None, league_code=None, live_odds=None):
    is_ht   = lp.get("is_first_half", False)
    ht_rem  = lp.get("ht_remaining_min", 0)
    ms_rem  = lp.get("remaining_min", 90)
    total_g = int(h_score or 0) + int(a_score or 0)
    if ms_rem <= 3: return []
    if is_ht and ht_rem <= 2: return []

    totals   = (live_odds or {}).get("totals", {})
    h2h_o    = (live_odds or {}).get("h2h", {})
    has_odds = bool(totals or h2h_o)

    cands = []
    def add(mkt, prob, why, pri, done_at=None, odd=None):
        if done_at is not None and total_g > done_at: return
        p = float(prob or 0)
        if has_odds:
            if odd is None or float(odd) <= 1.10: return
            imp  = 100 / float(odd)
            edge = round(p - imp, 1)
            label = f"oran {odd}" + (f" ⚡VALUE +{edge:.0f}%" if edge >= 3 else "")
            cands.append({"market":mkt,"prob":p,"odd":odd,"why":f"{why} | {label}","priority":pri,"value":edge})
        else:
            if 55 <= p <= 90:
                cands.append({"market":mkt,"prob":p,"odd":None,"why":why,"priority":pri,"value":0})

    add(f"{h_name} Kazanır", lp.get("p_next_h",50)*0.7, "1 kazanır", 20, odd=h2h_o.get("1"))
    add("Beraberlik",        30,                          "beraberlik",21, odd=h2h_o.get("X"))
    add(f"{a_name} Kazanır", lp.get("p_next_a",50)*0.7, "2 kazanır", 22, odd=h2h_o.get("2"))
    add(f"{h_name} Gol Atar", lp.get("p_next_h",0), "ev baskısı", 1)
    add(f"{a_name} Gol Atar", lp.get("p_next_a",0), "dep atağı",  2)
    for thr_str, over_odd in totals.items():
        if "_over" not in thr_str: continue
        try: thr = float(thr_str.replace("_over",""))
        except: continue
        under_odd  = totals.get(f"{thr}_under")
        done_thr   = int(thr - 0.5)
        add(f"{thr} Üst", lp.get(f"o{int(thr*10)}",0), f"{int(thr+0.5)}+ gol", int(thr*10)+1, done_at=done_thr, odd=over_odd)
        add(f"{thr} Alt", lp.get(f"u{int(thr*10)}",0), f"max {int(thr-0.5)} gol", int(thr*10)+2, odd=under_odd)
    if not has_odds:
        add("MS 1.5 Üst",lp.get("o15",0),"2+ gol",   4,done_at=0)
        add("MS 1.5 Alt",lp.get("u15",0),"max 1 gol",14)
        add("MS 2.5 Üst",lp.get("o25",0),"3+ gol",   6,done_at=1)
        add("MS 2.5 Alt",lp.get("u25",0),"max 2 gol",8)
        add("MS 3.5 Alt",lp.get("u35",0),"max 3 gol",10)
        add("KG VAR",    lp.get("p_kg_var",0),"her iki takım atar",11)
        if total_g == 0:
            add("İlk Gol",lp.get("p_next_goal",0),"maçta gol olur",5)
    if is_ht and ht_rem >= 4:
        add("İY 0.5 Üst",lp.get("ht_o5",0),   f"İY gol gelir {ht_rem}dk",3,done_at=0)
        add("İY 0.5 Alt",lp.get("ht_u5",0),   "İY gol gelmez",           12)
        add("İY KG VAR", lp.get("ht_kg_var",0),"İY her iki takım atar",  13)
    if is_ht and ht_rem >= 7:
        add("İY 1.5 Üst",lp.get("ht_o15",0),f"İY 2+ gol {ht_rem}dk",7,done_at=0)
        add("İY 1.5 Alt",lp.get("ht_u15",0),"İY max 1 gol",          15)

    cands.sort(key=lambda x:(-x.get("value",0),-x["prob"],x["priority"]))
    seen,result=[],[]
    for c in cands:
        if c["market"] not in seen:
            seen.append(c["market"])
            result.append(c)
    return result[:6]

def classify_confidence(model_pct, oa, hf, af, h2h, market_key=None, pattern_data=None, hist_key=None):
    """
    Compute GÜÇLÜ / ORTA RİSK / YÜKSEK RİSK from real numbers the app has
    already calculated — NOT from any word the LLM wrote. This is the
    single source of truth for what gets displayed as 'BANKO'.

    market_key: "1" | "X" | "2" | None (None = skip market-vs-model gap check,
                used for goal markets like over/under where oa['imp'] doesn't apply)
    pattern_data / hist_key: (opsiyonel) analyze_score_patterns() çıktısı ve
                bakılacak alan adı (örn. "hist_o25", "hist_ht_o15") — gerçek
                geçmiş-maç isabet oranını modelin sayısıyla karşılaştırır.
                Örneklem <30 ise kriter eklenmez (az veriyle güven şişirilmez).
    """
    reasons = []
    score = 0
    n_criteria = 0

    n_criteria += 1
    if model_pct >= 62:
        score += 1
        reasons.append(f"Model olasılığı yüksek (%{model_pct:.0f})")
    elif model_pct < 45:
        reasons.append(f"Model olasılığı düşük (%{model_pct:.0f})")
    else:
        reasons.append(f"Model olasılığı orta (%{model_pct:.0f})")

    has_real_odds = bool(oa) and odds_provenance(oa.get("_source", "")).get("is_real", False)
    n_criteria += 1
    if has_real_odds:
        score += 1
        reasons.append(f"Gerçek bookmaker oranı mevcut ({oa.get('_source')})")
    else:
        reasons.append("Gerçek oran yok — doğrulanamıyor")

    if has_real_odds and market_key and oa.get("imp"):
        imp_key = {"1": "p1", "X": "px", "2": "p2"}.get(market_key)
        if imp_key:
            imp_pct = oa["imp"].get(imp_key, model_pct)
            gap = abs(model_pct - imp_pct)
            n_criteria += 1
            if gap <= 12:
                score += 1
                reasons.append(f"Model-piyasa uyumu iyi (fark %{gap:.0f})")
            else:
                reasons.append(f"Model-piyasa farkı büyük (%{gap:.0f}) — dikkatli ol")

    n_h = hf.get("n", 0) if hf else 0
    n_a = af.get("n", 0) if af else 0
    n_criteria += 1
    if min(n_h, n_a) >= 5:
        score += 1
        reasons.append(f"Yeterli form verisi ({n_h}/{n_a} maç)")
    else:
        reasons.append(f"Form verisi az ({n_h}/{n_a} maç)")

    if h2h and h2h.get("n", 0) >= 3:
        n_criteria += 1
        score += 1
        reasons.append(f"H2H verisi mevcut ({h2h['n']} maç)")

    # Gerçek geçmiş-maç backtest kriteri (varsa) — bu kriter model %'sinin
    # geçmişte gerçekten o civarda gerçekleştiğini doğrular (kalibrasyon).
    if pattern_data and hist_key and pattern_data.get("n", 0) >= 30:
        hist_pct = pattern_data.get(hist_key, model_pct)
        gap = abs(model_pct - hist_pct)
        n_criteria += 1
        if gap <= 12:
            score += 1
            reasons.append(f"Geçmiş {pattern_data['n']} benzer maçta gerçekleşme oranı uyumlu "
                           f"(%{hist_pct:.0f}, model %{model_pct:.0f})")
        else:
            reasons.append(f"Geçmiş veri modelle uyuşmuyor (geçmiş %{hist_pct:.0f} vs model %{model_pct:.0f})")
    elif pattern_data and hist_key and pattern_data.get("n", 0) < 30:
        reasons.append(f"⚠️ Sadece {pattern_data.get('n', 0)} benzer maç bulundu — backtest kriteri sayılmadı")

    ratio = score / max(1, n_criteria)
    if ratio >= 0.8 and model_pct >= 62:
        label, emoji, cls = "GÜÇLÜ", "🟢", "banko"
    elif ratio >= 0.5:
        label, emoji, cls = "ORTA RİSK", "🟡", "orta"
    else:
        label, emoji, cls = "YÜKSEK RİSK", "🔴", "risky"

    return {"label": label, "emoji": emoji, "cls": cls, "reasons": reasons,
            "score": score, "of": n_criteria, "pct": model_pct}


def build_confidence_ranked_picks(stats, oa, hf, af, h2h, h_name, a_name, pattern_data=None):
    """Rank market picks and reserve BANKO for high model probability + adequate form data."""
    if not stats or not stats.get("model_available", True):
        return []
    candidates = [
        (f"{h_name} Kazanır (1)", stats.get("p1", 0), "1", None, "o1"),
        ("Beraberlik (X)", stats.get("px", 0), "X", None, "ox"),
        (f"{a_name} Kazanır (2)", stats.get("p2", 0), "2", None, "o2"),
        (f"Çifte Şans 1X ({h_name} kaybetmez)", stats.get("p1", 0) + stats.get("px", 0), None, None, None),
        (f"Çifte Şans X2 ({a_name} kaybetmez)", stats.get("px", 0) + stats.get("p2", 0), None, None, None),
        ("Çifte Şans 12 (beraberlik yok)", stats.get("p1", 0) + stats.get("p2", 0), None, None, None),
        ("2.5 Üst", stats.get("u25", 0), None, "hist_o25", "o25_ov"),
        ("2.5 Alt", stats.get("alt25", 0), None, None, "o25_un"),
        ("3.5 Üst", stats.get("u35", 0), None, "hist_o35", None),
        ("MS KG VAR", stats.get("kg", 0), None, "hist_btts", None),
        ("MS KG YOK", stats.get("kgy", 0), None, None, None),
        ("İlk Yarı 1.5 Üst", stats.get("ht_o15", 0), None, "hist_ht_o15", None),
        ("İlk Yarı 0.5 Alt", stats.get("ht_u05", 0), None, None, None),
    ]
    n_h = hf.get("n", 0) if hf else 0
    n_a = af.get("n", 0) if af else 0
    form_ok = min(n_h, n_a) >= 5
    coverage_ok = float(stats.get("coverage_pct", 0) or 0) >= 99.0
    has_real_odds = bool(oa) and odds_provenance(oa.get("_source", "")).get("is_real", False)

    ranked = []
    for label, pct, mkey, hist_key, odds_key in candidates:
        pct = max(0.0, min(100.0, float(pct or 0.0)))
        conf = classify_confidence(pct, oa, hf, af, h2h, market_key=mkey,
                                   pattern_data=pattern_data, hist_key=hist_key)
        actual_odds = None
        if has_real_odds and odds_key and oa.get(odds_key) not in (None, "", 0):
            try:
                _price = float(oa[odds_key])
                if math.isfinite(_price) and _price > 1.0:
                    actual_odds = _price
            except (TypeError, ValueError, OverflowError):
                actual_odds = None
        market_implied_pct = None
        if actual_odds is not None:
            # Prefer de-vigged 1X2 implied probabilities from analyze_odds().
            _imp_key = {"1": "p1", "X": "px", "2": "p2"}.get(mkey)
            if _imp_key and isinstance(oa.get("imp"), dict):
                _imp_val = oa["imp"].get(_imp_key)
                if _imp_val is not None:
                    market_implied_pct = round(float(_imp_val), 2)
            # For O/U 2.5, remove the book margin only if both sides' real prices exist.
            elif odds_key in ("o25_ov", "o25_un"):
                try:
                    _over = float(oa.get("o25_ov"))
                    _under = float(oa.get("o25_un"))
                    if _over > 1 and _under > 1:
                        _inv_over, _inv_under = 1.0 / _over, 1.0 / _under
                        _sum_inv = _inv_over + _inv_under
                        _chosen_inv = _inv_over if odds_key == "o25_ov" else _inv_under
                        market_implied_pct = round(_chosen_inv / _sum_inv * 100.0, 2)
                except (TypeError, ValueError, ZeroDivisionError, OverflowError):
                    market_implied_pct = None
        value_edge_pct = (round(pct - market_implied_pct, 2)
                          if market_implied_pct is not None else None)
        expected_return_pct = (round((pct / 100.0 * actual_odds - 1.0) * 100.0, 2)
                               if actual_odds is not None else None)
        # The term BANKO is reserved for high-probability selections with real
        # book prices, positive model-vs-market edge and adequate input coverage.
        # This remains a model signal, not a promise of profit.
        is_banko = (pct >= 72.0 and form_ok and coverage_ok and actual_odds is not None
                    and market_implied_pct is not None and value_edge_pct is not None
                    and value_edge_pct >= 3.0 and expected_return_pct is not None
                    and expected_return_pct >= 3.0)
        if is_banko:
            label_conf, emoji, cls = "GÜÇLÜ", "🟢", "banko"
        elif pct >= 45:
            label_conf, emoji, cls = "ORTA RİSK", "🟡", "orta"
        else:
            label_conf, emoji, cls = "YÜKSEK RİSK", "🔴", "risky"
        reasons = list(conf.get("reasons", []))
        if not form_ok:
            reasons.append(f"Veri yetersiz: form örneklemi {n_h}/{n_a}; banko engellendi")
        if not coverage_ok:
            reasons.append(f"Skor kapsamı %{stats.get('coverage_pct', 0)}; banko engellendi")
        if actual_odds is None or market_implied_pct is None:
            reasons.append("Gerçek ilgili piyasa oranı veya piyasa olasılığı yok; banko/value doğrulanmadı")
        elif value_edge_pct is None or value_edge_pct < 3.0 or expected_return_pct is None or expected_return_pct < 3.0:
            reasons.append("Gerçek oran var ancak model avantajı eşiği karşılanmadı")
        ranked.append({
            "market": label, "label": label_conf, "emoji": emoji, "cls": cls,
            "pct": round(pct, 2), "score": conf.get("score", 0), "of": conf.get("of", 0),
            "reasons": reasons, "odds": actual_odds, "has_real_odds": has_real_odds,
            "market_implied_pct": market_implied_pct, "value_edge_pct": value_edge_pct,
            "expected_return_pct": expected_return_pct,
        })
    ranked.sort(key=lambda x: (x["label"] != "GÜÇLÜ", -x["pct"], -x["score"]))
    return ranked


def compute_final_score_pick(top_ms, top_ht, pattern_data=None, min_pattern_n=30):
    """Return full mathematical score rankings; historical frequencies stay separate.

    Earlier code truncated candidate lists to the ten highest scores and blended
    the score frequency of similar-odds matches into the model probability. That
    made a historical frequency look like a Poisson probability. This function
    now retains every score in the input distribution and reports the optional
    historical sample percentage as a separate field.
    """
    pattern_n = pattern_data.get("n", 0) if pattern_data else 0

    def build(top_list, historical_key):
        hist = {}
        if pattern_data and pattern_n >= min_pattern_n:
            hist = pattern_data.get(historical_key, {}) or {}
            if not hist:
                hist = pattern_data.get("ms_top" if historical_key == "ms_all_pct" else "ht_top", {}) or {}
        results = []
        for (h, a), pct in top_list:
            score = f"{h}-{a}"
            hist_pct = hist.get(score) if pattern_n >= min_pattern_n else None
            results.append({
                "score": score,
                "pct": round(float(pct), 3),
                "poisson_pct": round(float(pct), 3),
                "pattern_pct": round(float(hist_pct), 3) if hist_pct is not None else None,
            })
        results.sort(key=lambda x: -x["pct"])
        return results

    ms_probs = build(top_ms, "ms_all_pct")
    ht_probs = build(top_ht, "ht_all_pct")
    return {
        "ms": ms_probs, "ms_pattern_weight": 0.0, "ms_pattern_n": pattern_n,
        "ht": ht_probs, "ht_pattern_weight": 0.0, "ht_pattern_n": pattern_n,
    }


def _score_result_class(score_str):
    """'2-1' -> '1' (ev kazanır), '1-1' -> 'X', '0-2' -> '2'"""
    try:
        h, a = (int(x) for x in score_str.split("-"))
    except Exception:
        return None
    if h > a: return "1"
    if h < a: return "2"
    return "X"


def compute_surprise_score(ms_blended, min_gap=0.1):
    """Select a lower-probability, model-supported score, including high-goal outcomes."""
    if not ms_blended:
        return None
    ranked = sorted(ms_blended, key=lambda x: -float(x.get("pct", 0.0)))
    top = ranked[0]
    top_class = _score_result_class(top.get("score", ""))
    # Check high-scoring outcomes across the full distribution, not just top 5.
    for cand in ranked:
        try:
            hg, ag = (int(x) for x in cand["score"].split("-"))
            pct = float(cand.get("pct", 0.0))
        except Exception:
            continue
        if cand["score"] != top.get("score") and hg + ag >= 4 and min_gap <= pct <= 20:
            return cand
    for cand in ranked:
        try:
            pct = float(cand.get("pct", 0.0))
        except (TypeError, ValueError):
            continue
        if (cand.get("score") != top.get("score") and pct >= min_gap
                and _score_result_class(cand.get("score", "")) != top_class):
            return cand
    return None


def score_probability(score_rows, home_goals, away_goals):
    """Return the model probability for an exact score from a score matrix/list."""
    if isinstance(score_rows, dict):
        return float(score_rows.get((int(home_goals), int(away_goals)), 0.0))
    for item in score_rows or []:
        try:
            (h, a), pct = item
            if int(h) == int(home_goals) and int(a) == int(away_goals):
                return float(pct)
        except (TypeError, ValueError):
            continue
    return 0.0


def build_surprise_scenarios(top_ms, top_ht, stats, limit=3):
    """Rank special and high-goal scenarios by calculated model probability."""
    candidates = []
    spec = [
        ("İY 2-1", "İY", 2, 1),
        ("İY 1-2", "İY", 1, 2),
        ("İY 2-2", "İY", 2, 2),
        ("MS 3-3", "MS", 3, 3),
    ]
    seen = set()
    for label, period, hg, ag in spec:
        rows = top_ht if period == "İY" else top_ms
        pct = score_probability(rows, hg, ag)
        if pct >= 0.1:
            candidates.append({"label": label, "pct": pct, "period": period, "score": f"{hg}-{ag}", "reason": "Özel skor senaryosu"})
            seen.add((period, hg, ag))

    combo_pct = dict(stats.get("combos", [])) if stats else {}
    for combo, label in (("1/2", "İY/MS 1/2"), ("2/1", "İY/MS 2/1")):
        pct = float(combo_pct.get(combo, 0.0))
        if pct >= 0.1:
            candidates.append({"label": label, "pct": pct, "period": "İY/MS", "score": combo, "reason": "Bir takım geriden gelerek kazanır"})

    for (hg, ag), pct in (top_ms or []):
        if hg + ag >= 4 and pct >= 0.1 and ("MS", hg, ag) not in seen:
            candidates.append({"label": f"MS {hg}-{ag}", "pct": float(pct), "period": "MS", "score": f"{hg}-{ag}", "reason": "Yüksek toplam gol senaryosu"})

    # Avoid repeated labels and make sure the UI never invents an odds figure.
    unique = {}
    for c in candidates:
        if c["label"] not in unique or c["pct"] > unique[c["label"]]["pct"]:
            unique[c["label"]] = c
    return sorted(unique.values(), key=lambda c: -c["pct"])[:limit]


def _market_risk_level(pct, has_odds, edge, ev, form_ok, coverage_ok):
    """GÜÇLÜ yalnızca gerçek oran + model avantajı + yeterli veri varsa verilir (uydurma kesinlik yok)."""
    if (pct >= 55.0 and form_ok and coverage_ok and has_odds
            and edge is not None and edge >= 3.0 and ev is not None and ev >= 3.0):
        return "GÜÇLÜ", "🟢", "banko"
    if pct >= 45.0:
        return "ORTA RİSK", "🟡", "orta"
    return "YÜKSEK RİSK", "🔴", "risky"


def build_btts_market_rows(stats, btts_odds, hf, af, h2h, pattern_data=None):
    """İddaa 'İlk Yarı KG / Maç Sonu KG' birleşik pazarı (tek bahis).

    İlk yarıda atılan gol maç sonunda silinmez: İY KG VAR ⇒ MS KG VAR. Bu yüzden
    İY KG VAR / MS KG VAR = İY KG VAR olayıdır, İY KG VAR / MS KG YOK imkânsızdır.
    Olasılıklar ortak (İY→2Y→MS) skor modelinden gelir.
    """
    if (not stats or not stats.get("model_available", False) or stats.get("kg_vv") is None):
        return []
    n_h = hf.get("n", 0) if hf else 0
    n_a = af.get("n", 0) if af else 0
    form_ok = min(n_h, n_a) >= 5
    coverage_ok = float(stats.get("coverage_pct", 0) or 0) >= 99.0
    hist_iy = hist_ms = None
    if pattern_data and pattern_data.get("n", 0) >= 30:
        hist_iy = pattern_data.get("hist_ht_btts")
        hist_ms = pattern_data.get("hist_btts")
    defs = [
        ("İY KG VAR / MS KG VAR", "vv", stats["kg_vv"], "yes/yes", ("iy", "yes"),
         hist_iy),
        ("İY KG YOK / MS KG VAR", "yv", stats["kg_yv"], "no/yes", None,
         (hist_ms - hist_iy) if (hist_iy is not None and hist_ms is not None) else None),
        ("İY KG YOK / MS KG YOK", "yy", stats["kg_yy"], "no/no", ("ms", "no"),
         (100.0 - hist_ms) if hist_ms is not None else None),
    ]
    rows = []
    for label, code, pct, combo_key, equiv, hist in defs:
        pct = max(0.0, min(100.0, float(pct or 0.0)))
        odds = book = market_pct = source = None
        equivalent = False
        combo = btts_odds.get("combo") if isinstance(btts_odds, dict) else None
        if isinstance(combo, dict) and combo.get("available"):
            _o = combo.get("best_odds", {}).get(combo_key)
            if _o and float(_o) > 1.0:
                odds = float(_o); book = combo.get("best_book", {}).get(combo_key); source = combo.get("source")
                _mp = combo.get("consensus_pct", {}).get(combo_key)
                market_pct = round(float(_mp), 2) if _mp is not None else None
        if odds is None and equiv and isinstance(btts_odds, dict):
            summ = btts_odds.get(equiv[0])
            if isinstance(summ, dict) and summ.get("available"):
                _o = summ.get("best_odds", {}).get(equiv[1])
                if _o and float(_o) > 1.0:
                    odds = float(_o); book = summ.get("best_book", {}).get(equiv[1]); source = summ.get("source")
                    equivalent = True
                    _mp = summ.get("consensus_pct", {}).get(equiv[1])
                    market_pct = round(float(_mp), 2) if _mp is not None else None
        edge = round(pct - market_pct, 2) if market_pct is not None else None
        ev = round((pct / 100.0 * odds - 1.0) * 100.0, 2) if odds else None
        risk, emoji, cls = _market_risk_level(pct, odds is not None, edge, ev, form_ok, coverage_ok)
        reasons = [f"Model %{pct:.1f} (ortak İY→MS skor modeli)"]
        reasons.append(("Eşdeğer tekil pazar oranı kullanıldı" if equivalent else "Gerçek oran bulundu")
                       if odds else "Gerçek oran bulunamadı — EV/piyasa hesaplanmadı")
        if not form_ok:
            reasons.append(f"Form örneklemi az ({n_h}/{n_a})")
        if not coverage_ok:
            reasons.append("Skor kapsamı yetersiz")
        if hist is not None:
            reasons.append(f"Geçmiş benzer maçlarda %{float(hist):.0f} (n={pattern_data['n']})")
        rows.append({
            "market": label, "code": code, "pct": round(pct, 2),
            "odds": odds, "book": book, "market_pct": market_pct, "edge": edge, "ev": ev,
            "label": risk, "emoji": emoji, "cls": cls, "reasons": reasons,
            "source": source, "equivalent": equivalent,
        })
    return rows


def render_btts_panel(stats, btts_odds, hf, af, h2h, pattern_data=None):
    """Analiz ekranı: İddaa'daki birleşik İY KG / MS KG pazarı."""
    st.markdown("#### ⚽ İlk Yarı KG / Maç Sonu KG (İddaa birleşik pazar)")
    rows = build_btts_market_rows(stats, btts_odds, hf, af, h2h, pattern_data)
    if not rows:
        st.info("Skor modeli yok; KG pazarları hesaplanmadı.")
        return
    table = []
    for r in rows:
        src = "—"
        if r["book"]:
            src = f"{r['book']} ({r['source']})" + (" · eşdeğer tekil pazar" if r["equivalent"] else "")
        table.append({
            "Pazar": r["market"],
            "Model olasılığı %": f"{r['pct']:.2f}",
            "Gerçek bahis oranı": f"{r['odds']:.2f}" if r["odds"] else "Bulunamadı",
            "Oran kaynağı": src,
            "Piyasa olasılığı %": f"{r['market_pct']:.2f}" if r["market_pct"] is not None else "Bulunamadı",
            "Fark (puan)": f"{r['edge']:+.2f}" if r["edge"] is not None else "—",
            "Beklenen değer (EV) %": f"{r['ev']:+.2f}" if r["ev"] is not None else "Hesaplanamadı",
            "Güven / Risk": f"{r['emoji']} {r['label']}",
        })
    st.dataframe(pd.DataFrame(table), use_container_width=True, hide_index=True)
    st.caption(f"Tekil model olasılıkları (bilgi): İY KG VAR %{stats.get('ht_kg', 0)} · MS KG VAR %{stats.get('ms_kg', 0)}. "
               "İY KG VAR / MS KG YOK imkânsızdır (ilk yarıda atılan gol silinmez); "
               "bu yüzden 'İY KG VAR / MS KG VAR' olasılığı İY KG VAR ile aynıdır.")
    notes = (btts_odds or {}).get("notes") if isinstance(btts_odds, dict) else None
    if btts_odds is None:
        st.caption("KG oranları çekilmedi. Kenar çubuğunda özel pazar oranlarını açın; oran yoksa uydurulmaz.")
    elif notes:
        st.caption(" · ".join(notes))
    st.caption("EV kalibre edilmemiş model olasılığına dayanır; kâr garantisi değildir.")


def render_special_market_panel(score_model, special_odds):
    """Show model probabilities beside real HT/FT/exact-score prices when available."""
    st.markdown("#### 🎯 Sürpriz senaryolar: model olasılığı × gerçek piyasa oranı")
    if not score_model:
        st.info("Skor modeli için yeterli veri yok; özel senaryo olasılıkları hesaplanmadı.")
        return
    if not special_odds or not special_odds.get("available"):
        reason = (special_odds or {}).get("reason") if isinstance(special_odds, dict) else None
        st.caption(reason or "İY/MS ve kesin skor oranları çekilmedi. Kenar çubuğundan özel pazar çekimini açın; API bu pazarı/maçı desteklemiyorsa oran gösterilmez.")
    markets = (special_odds or {}).get("markets", {}) if isinstance(special_odds, dict) else {}
    combo_probs = dict(score_model.get("combos", []) or [])
    rows = []
    target_rows = [
        ("İY/MS 1/2", "halftime_fulltime", "1/2", "combo", None),
        ("İY/MS 2/1", "halftime_fulltime", "2/1", "combo", None),
        ("İY/MS 1/1", "halftime_fulltime", "1/1", "combo", None),
        ("İY/MS X/2", "halftime_fulltime", "X/2", "combo", None),
        ("İY 2-1", "correct_score_h1", "2-1", "ht", (2, 1)),
        ("İY 1-2", "correct_score_h1", "1-2", "ht", (1, 2)),
        ("İY 2-2", "correct_score_h1", "2-2", "ht", (2, 2)),
        ("MS 3-3", "correct_score", "3-3", "ms", (3, 3)),
    ]
    for label, market_key, outcome_key, model_kind, score in target_rows:
        if model_kind == "combo":
            model_pct = float(combo_probs.get(outcome_key, 0.0))
        else:
            mat = score_model.get("ht_mat" if model_kind == "ht" else "ms_mat", {})
            model_pct = float(mat.get(score, 0.0))
        market = markets.get(market_key, {}) if isinstance(markets, dict) else {}
        best_odds = market.get("best_odds", {}).get(outcome_key)
        best_book = market.get("best_book", {}).get(outcome_key)
        market_pct = market.get("consensus_pct", {}).get(outcome_key)
        edge = (round(model_pct - float(market_pct), 2) if market_pct is not None else None)
        ev = (round((model_pct / 100.0 * float(best_odds) - 1.0) * 100.0, 2)
              if best_odds and float(best_odds) > 1.0 else None)
        if best_odds is None:
            signal = "Gerçek oran yok"
        elif market_pct is None:
            signal = "Piyasa olasılığı hesaplanamadı"
        elif edge is not None and edge >= 3.0 and ev is not None and ev >= 3.0:
            signal = "Model lehine izleme sinyali"
        elif edge is not None and edge <= -3.0:
            signal = "Piyasa modelden güçlü"
        else:
            signal = "Avantaj eşiği karşılanmadı"
        rows.append({
            "Senaryo": label, "Model olasılığı %": round(model_pct, 3),
            "Piyasa olasılığı %": f"{float(market_pct):.2f}" if market_pct is not None else "—",
            "En iyi oran": f"{float(best_odds):.2f}" if best_odds else "—",
            "Oran kaynağı": best_book or "—", "Fark (yüzde puan)": f"{edge:+.2f}" if edge is not None else "—",
            "Teorik EV %": f"{ev:+.2f}" if ev is not None else "—", "Sinyal": signal,
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption("Model olasılığı ile piyasa olasılığı ayrı gösterilir. Teorik EV kalibre edilmemiş model varsayımına dayanır; gerçek kârlılık iddiası değildir. Fiyat bulunmayan pazarlarda oran üretilmez.")


def render_vs_ui(match, hf, af, h2h, hxg, axg, h_htxg, a_htxg,
                 stats, top_ms, top_ht, h_stand, a_stand, h_sc, a_sc,
                 analysis_text, odds_analysis=None, pattern_data=None):
    h   = match["homeTeam"]["name"]
    a   = match["awayTeam"]["name"]
    utc = match.get("utcDate","")[:16].replace("T"," ")
    secs, scenarios, preds, iy_special, ms_special = parse_analysis(analysis_text)
    fv  = lambda d,k,dv=0: d.get(k,dv) if d else dv
    hs  = h_stand or {}; as_ = a_stand or {}

    st.markdown(f"""
<div class="vs-wrapper">
  <div class="vs-header">
    <div class="vs-team home">
      <div class="t-name">{h}</div>
      <div class="t-league">{sel_label}</div>
    </div>
    <div class="vs-middle">
      <div class="vs-badge">
        <div class="vb-vs">VS</div>
        <div class="vb-time">{utc[11:16]}</div>
        <div class="vb-date">{utc[:10]}</div>
      </div>
    </div>
    <div class="vs-team away">
      <div class="t-name">{a}</div>
      <div class="t-league">{sel_label}</div>
    </div>
  </div>
""", unsafe_allow_html=True)

    total_xg = hxg + axg
    h_pct = round(hxg / total_xg * 100) if total_xg > 0 else 50
    a_pct = 100 - h_pct
    st.markdown(f"""
  <div class="xg-bar-section">
    <div class="xg-label">
      <span style="color:#2563eb">xG {hxg}</span>
      <span style="color:#a8c4d8;font-size:.78rem">BEKLENEN GOL (xG)</span>
      <span style="color:#dc2626">xG {axg}</span>
    </div>
    <div class="xg-bar-wrap">
      <div class="xg-bar-home" style="width:{h_pct}%">{hxg}</div>
      <div class="xg-bar-mid">·</div>
      <div class="xg-bar-away" style="width:{a_pct}%">{axg}</div>
    </div>
    <div class="xg-label">
      <span>İY xG: {h_htxg}</span>
      <span style="color:#8fa9c1">Toplam: {round(total_xg,2)}</span>
      <span>İY xG: {a_htxg}</span>
    </div>
  </div>
""", unsafe_allow_html=True)

    def better(hv, av, higher_is_better=True):
        if hv == av: hc, ac = "equal","equal"
        elif (hv > av) == higher_is_better: hc, ac = "better","worse"
        else: hc, ac = "worse","better"
        return hc, ac

    rows = []
    def add_row(lbl, hv, av, hib=True, fmt=str):
        hc, ac = better(hv, av, hib)
        rows.append((lbl, fmt(hv), fmt(av), hc, ac))

    if hs and as_:
        add_row("Sıra", hs.get('position',0), as_.get('position',0), hib=False)
        add_row("Puan", hs.get('points',0), as_.get('points',0))
        add_row("Galibiyet", hs.get('won',0), as_.get('won',0))
        add_row("Gol AV", hs.get('goalDifference',0), as_.get('goalDifference',0))

    h_sc_str = f"{h_sc.get('name','?')} ({h_sc.get('goals',0)}⚽)" if h_sc else "?"
    a_sc_str = f"{a_sc.get('name','?')} ({a_sc.get('goals',0)}⚽)" if a_sc else "?"

    vc_html = '<div class="vs-compare">'
    vc_html += '<div class="dp-section-title" style="margin-bottom:8px">PUAN DURUMU KARŞILAŞTIRMA</div>'
    for lbl, hv, av, hc, ac in rows:
        vc_html += f"""
<div class="vc-row">
  <div class="vc-home"><span class="vc-val {hc}">{hv}</span></div>
  <div class="vc-label">{lbl}</div>
  <div class="vc-away"><span class="vc-val {ac}">{av}</span></div>
</div>"""
    vc_html += f"""
<div class="vc-row">
  <div class="vc-home"><span style="font-size:.72rem;color:#2563eb">{h_sc_str}</span></div>
  <div class="vc-label">Golcü</div>
  <div class="vc-away"><span style="font-size:.72rem;color:#dc2626">{a_sc_str}</span></div>
</div>"""
    vc_html += "</div>"
    st.markdown(vc_html, unsafe_allow_html=True)

    dp_html = '<div class="data-panel">'

    def form_badges_html(form_list):
        html = '<div class="form-badges">'
        for r in form_list[:8]:
            cls = "fb g" if r=="G" else "fb b" if r=="B" else "fb m"
            html += f'<div class="{cls}">{r}</div>'
        html += "</div>"
        return html

    def score_list_html(scores, label=""):
        html = f'<div class="dp-section-title" style="margin-top:10px">{label}</div>'
        html += '<div class="score-list">'
        for s in scores[:5]:
            html += f'<span class="sc-badge">{s}</span>'
        html += "</div>"
        return html

    def stat_rows_html(rows_data):
        html = ""
        for lbl, val, cls in rows_data:
            html += f'<div class="dp-row"><span class="dr-label">{lbl}</span><span class="dr-val {cls}">{val}</span></div>'
        return html

    def color_class(val, good_thresh, bad_thresh, higher_is_good=True):
        if higher_is_good:
            return "good" if val >= good_thresh else "bad" if val <= bad_thresh else ""
        else:
            return "good" if val <= good_thresh else "bad" if val >= bad_thresh else ""

    h_stat_rows = [
        ("Maç Sayısı", fv(hf,"n"), ""),
        ("Form Puanı", f"{fv(hf,'pts5')}/15 (%{fv(hf,'pts_pct')})",
         color_class(fv(hf,"pts5"),9,4)),
        ("Gol Ort (tüm)", f"{fv(hf,'avg_gf')} attı / {fv(hf,'avg_gc')} yedi", ""),
        ("İç Saha Gol", f"{fv(hf,'h_avg_gf')} / {fv(hf,'h_avg_gc')} ({fv(hf,'h_n')} maç)", ""),
        ("İY Gol", f"{fv(hf,'ht_avg_gf')} attı / {fv(hf,'ht_avg_gc')} yedi", ""),
        ("2Y Gol", f"{fv(hf,'st_avg_gf')} attı / {fv(hf,'st_avg_gc')} yedi", ""),
        ("Gol Zamanı", f"%{fv(hf,'ht_pct',45)} İY / %{fv(hf,'st_pct',55)} 2Y",
         "warn" if fv(hf,"st_pct",55)>=60 else ""),
        ("KG VAR", f"{fv(hf,'btts')}/{fv(hf,'n')} maç",
         color_class(fv(hf,"btts"), fv(hf,"n",1)*0.6, fv(hf,"n",1)*0.3)),
        ("2.5 Üst", f"{fv(hf,'o25')}/{fv(hf,'n')} maç", ""),
        ("3.5 Üst", f"{fv(hf,'o35')}/{fv(hf,'n')} maç", ""),
        ("Kuru Kaldı", f"{fv(hf,'cs')}/{fv(hf,'n')} maç",
         color_class(fv(hf,"cs"), fv(hf,"n",1)*0.4, 0)),
        ("Gol Atamadı", f"{fv(hf,'fts')}/{fv(hf,'n')} maç",
         color_class(fv(hf,"fts"), 0, fv(hf,"n",1)*0.3, higher_is_good=False)),
        ("Seri", fv(hf,"streak","?"), "warn"),
    ]

    a_stat_rows = [
        ("Maç Sayısı", fv(af,"n"), ""),
        ("Form Puanı", f"{fv(af,'pts5')}/15 (%{fv(af,'pts_pct')})",
         color_class(fv(af,"pts5"),9,4)),
        ("Gol Ort (tüm)", f"{fv(af,'avg_gf')} attı / {fv(af,'avg_gc')} yedi", ""),
        ("Deplasman Gol", f"{fv(af,'a_avg_gf')} / {fv(af,'a_avg_gc')} ({fv(af,'a_n')} maç)", ""),
        ("İY Gol", f"{fv(af,'ht_avg_gf')} attı / {fv(af,'ht_avg_gc')} yedi", ""),
        ("2Y Gol", f"{fv(af,'st_avg_gf')} attı / {fv(af,'st_avg_gc')} yedi", ""),
        ("Gol Zamanı", f"%{fv(af,'ht_pct',45)} İY / %{fv(af,'st_pct',55)} 2Y",
         "warn" if fv(af,"st_pct",55)>=60 else ""),
        ("KG VAR", f"{fv(af,'btts')}/{fv(af,'n')} maç",
         color_class(fv(af,"btts"), fv(af,"n",1)*0.6, fv(af,"n",1)*0.3)),
        ("2.5 Üst", f"{fv(af,'o25')}/{fv(af,'n')} maç", ""),
        ("3.5 Üst", f"{fv(af,'o35')}/{fv(af,'n')} maç", ""),
        ("Kuru Kaldı", f"{fv(af,'cs')}/{fv(af,'n')} maç",
         color_class(fv(af,"cs"), fv(af,"n",1)*0.4, 0)),
        ("Gol Atamadı", f"{fv(af,'fts')}/{fv(af,'n')} maç",
         color_class(fv(af,"fts"), 0, fv(af,"n",1)*0.3, higher_is_good=False)),
        ("Seri", fv(af,"streak","?"), "warn"),
    ]

    dp_html += f"""
<div class="dp-col home-col">
  <div class="dp-section-title" style="color:#1d4ed8">{h} — FORM</div>
  {form_badges_html(hf.get('form_list',[]) if hf else [])}
  {stat_rows_html(h_stat_rows)}
  {score_list_html(hf.get('ms_scores',[]) if hf else [], "Son MS Skorlar")}
  {score_list_html(hf.get('ht_scores',[]) if hf else [], "Son İY Skorlar")}
</div>
<div class="dp-col">
  <div class="dp-section-title" style="color:#dc2626">{a} — FORM</div>
  {form_badges_html(af.get('form_list',[]) if af else [])}
  {stat_rows_html(a_stat_rows)}
  {score_list_html(af.get('ms_scores',[]) if af else [], "Son MS Skorlar")}
  {score_list_html(af.get('ht_scores',[]) if af else [], "Son İY Skorlar")}
</div>
"""
    dp_html += "</div>"
    st.markdown(dp_html, unsafe_allow_html=True)

    if h2h.get("n",0) > 0:
        h2h_html = f"""
<div class="h2h-panel">
  <div class="dp-section-title">H2H GEÇMİŞİ — Son {h2h['n']} Maç</div>
  <div style="display:grid;grid-template-columns:1fr 80px 1fr;gap:8px;align-items:center;margin:8px 0">
    <div style="text-align:right">
      <span style="font-size:1.4rem;font-weight:800;color:#60a5fa;font-family:'JetBrains Mono',monospace">{h2h['hw']}</span>
      <span style="font-size:.78rem;color:#2a4060;margin-left:4px">GALİBİYET</span>
    </div>
    <div style="text-align:center">
      <span style="font-size:1.4rem;font-weight:800;color:#fbbf24;font-family:'JetBrains Mono',monospace">{h2h['dr']}</span>
      <div style="font-size:.78rem;color:#2a4060">BERAB.</div>
    </div>
    <div>
      <span style="font-size:.78rem;color:#2a4060;margin-right:4px">GALİBİYET</span>
      <span style="font-size:1.4rem;font-weight:800;color:#f87171;font-family:'JetBrains Mono',monospace">{h2h['aw']}</span>
    </div>
  </div>
  <div style="display:grid;grid-template-columns:1fr 80px 1fr;gap:8px;margin-bottom:10px">
    <div style="text-align:right;font-size:.78rem;color:#2a4060">%{h2h['hw_pct']}</div>
    <div style="text-align:center;font-size:.78rem;color:#2a4060">%{h2h['dr_pct']}</div>
    <div style="text-align:left;font-size:.78rem;color:#2a4060">%{h2h['aw_pct']}</div>
  </div>
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:8px">
    <div>
      <div class="dp-section-title" style="margin-bottom:5px">İY Sonuçları</div>
      <div style="font-size:.78rem;color:#a8c4d8">{h}: {h2h['ht_hw']}G / X:{h2h['ht_dr']} / {a}: {h2h['ht_aw']}M</div>
      <div style="font-size:.78rem;color:#8fa9c1">%{h2h['ht_hw_pct']} / %{h2h['ht_dr_pct']} / %{h2h['ht_aw_pct']}</div>
    </div>
    <div>
      <div class="dp-section-title" style="margin-bottom:5px">Gol İstatistikleri</div>
      <div style="font-size:.78rem;color:#a8c4d8">Ort: {h2h['avg_goals']} gol/maç</div>
      <div style="font-size:.78rem;color:#8fa9c1">2.5Üst: %{h2h['o25_pct']} · KG VAR: %{h2h['btts_pct']}</div>
    </div>
  </div>
  <div class="dp-section-title" style="margin-bottom:5px">Son MS Skorları</div>
  <div class="h2h-score-list">{"".join(f'<span class="h2h-sc">{s}</span>' for s in h2h.get('ms_scores',[])[:6])}</div>
  <div class="dp-section-title" style="margin-top:8px;margin-bottom:5px">Son İY Skorları</div>
  <div class="h2h-score-list">{"".join(f'<span class="h2h-sc iy">{s}</span>' for s in h2h.get('ht_scores',[])[:6])}</div>
</div>
"""
        st.markdown(h2h_html, unsafe_allow_html=True)

    fav_ms = max(stats['p1'], stats['px'], stats['p2'])
    h_cls  = "fav-home" if stats['p1']==fav_ms else "default"
    x_cls  = "fav-draw" if stats['px']==fav_ms else "default"
    a_cls  = "fav-away" if stats['p2']==fav_ms else "default"

    st.markdown(f"""
<div class="prob-panel">
  <div class="dp-section-title">POİSSON MODELİ — MAÇSONU OLASILIKları</div>
  <div class="ms-trio">
    <div class="ms-box {h_cls}">
      <div class="mb-label">Ev Gal. (1)</div>
      <div class="mb-pct">%{stats['p1']}</div>
      <div class="mb-name">{h[:18]}</div>
    </div>
    <div class="ms-box {x_cls}">
      <div class="mb-label">Beraberlik (X)</div>
      <div class="mb-pct">%{stats['px']}</div>
      <div class="mb-name">Draw</div>
    </div>
    <div class="ms-box {a_cls}">
      <div class="mb-label">Dep Gal. (2)</div>
      <div class="mb-pct">%{stats['p2']}</div>
      <div class="mb-name">{a[:18]}</div>
    </div>
  </div>
  <div class="dp-section-title" style="margin-top:12px">İLK YARI OLASILIKları</div>
  <div class="ms-trio">
    <div class="ms-box {'fav-home' if stats['iy1']==max(stats['iy1'],stats['iyx'],stats['iy2']) else 'default'}">
      <div class="mb-label">İY Ev (1)</div>
      <div class="mb-pct">%{stats['iy1']}</div>
      <div class="mb-name">{h[:18]}</div>
    </div>
    <div class="ms-box {'fav-draw' if stats['iyx']==max(stats['iy1'],stats['iyx'],stats['iy2']) else 'default'}">
      <div class="mb-label">İY Berab. (X)</div>
      <div class="mb-pct">%{stats['iyx']}</div>
      <div class="mb-name">Draw</div>
    </div>
    <div class="ms-box {'fav-away' if stats['iy2']==max(stats['iy1'],stats['iyx'],stats['iy2']) else 'default'}">
      <div class="mb-label">İY Dep (2)</div>
      <div class="mb-pct">%{stats['iy2']}</div>
      <div class="mb-name">{a[:18]}</div>
    </div>
  </div>
</div>
""", unsafe_allow_html=True)

    def gol_cls(v):
        if v >= 65: return "high"
        if v >= 45: return "mid"
        return "low"

    st.markdown(f"""
<div class="gol-panel">
  <div class="dp-section-title">GOL OLASILIKları</div>
  <div class="gol-grid">
    <div class="gol-box {gol_cls(stats['kg'])}">
      <div class="gb-label">MS KG VAR</div>
      <div class="gb-val">%{stats['kg']}</div>
      <div class="gb-sub">İki taraf da gol atar</div>
    </div>
    <div class="gol-box {gol_cls(stats['kgy'])}">
      <div class="gb-label">MS KG YOK</div>
      <div class="gb-val">%{stats['kgy']}</div>
      <div class="gb-sub">En az biri gol atamaz</div>
    </div>
    <div class="gol-box {gol_cls(stats.get('ht_kg', 0))}">
      <div class="gb-label">İY KG VAR</div>
      <div class="gb-val">%{stats.get('ht_kg', 0)}</div>
      <div class="gb-sub">İlk yarıda iki taraf da gol atar</div>
    </div>
    <div class="gol-box {gol_cls(stats.get('ht_kgy', 0))}">
      <div class="gb-label">İY KG YOK</div>
      <div class="gb-val">%{stats.get('ht_kgy', 0)}</div>
      <div class="gb-sub">İlk yarıda en az biri gol atamaz</div>
    </div>
    <div class="gol-box {gol_cls(stats['u25'])}">
      <div class="gb-label">2.5 ÜST</div>
      <div class="gb-val">%{stats['u25']}</div>
      <div class="gb-sub">3+ gol atılır</div>
    </div>
    <div class="gol-box {gol_cls(stats['alt25'])}">
      <div class="gb-label">2.5 ALT</div>
      <div class="gb-val">%{stats['alt25']}</div>
      <div class="gb-sub">0/1/2 gol</div>
    </div>
    <div class="gol-box {gol_cls(stats['u35'])}">
      <div class="gb-label">3.5 ÜST</div>
      <div class="gb-val">%{stats['u35']}</div>
      <div class="gb-sub">4+ gol atılır</div>
    </div>
    <div class="gol-box {gol_cls(stats['u45'])}">
      <div class="gb-label">4.5 ÜST</div>
      <div class="gb-val">%{stats['u45']}</div>
      <div class="gb-sub">5+ gol atılır</div>
    </div>
    <div class="gol-box {gol_cls(stats['u6'])}">
      <div class="gb-label">6+ GOL</div>
      <div class="gb-val">%{stats['u6']}</div>
      <div class="gb-sub">6 veya daha fazla gol</div>
    </div>
    <div class="gol-box {gol_cls(stats['ht_o15'])}">
      <div class="gb-label">İY 1.5 ÜST</div>
      <div class="gb-val">%{stats['ht_o15']}</div>
      <div class="gb-sub">İlk yarıda 2+ gol</div>
    </div>
    <div class="gol-box {gol_cls(stats['ht_o25'])}">
      <div class="gb-label">İY 2.5 ÜST</div>
      <div class="gb-val">%{stats['ht_o25']}</div>
      <div class="gb-sub">İlk yarıda 3+ gol</div>
    </div>
  </div>
</div>
""", unsafe_allow_html=True)

    st.markdown('<div class="skor-panel"><div class="dp-section-title">EN OLASILIKLI MS SKORLARI</div>',
                unsafe_allow_html=True)
    skor_html = '<div class="skor-grid">'
    for i, ((hg,ag), prob) in enumerate(top_ms[:8]):
        cls = "skor-box rank1" if i==0 else "skor-box rank2" if i==1 else "skor-box rank3" if i==2 else "skor-box"
        skor_html += f'<div class="{cls}"><div class="sb-score">{hg}–{ag}</div><div class="sb-pct">%{round(prob,1)}</div></div>'
    skor_html += "</div>"
    st.markdown(skor_html + '<div class="dp-section-title" style="margin-top:12px">EN OLASILIKLI İY SKORLARI</div>',
                unsafe_allow_html=True)
    iy_html = '<div class="skor-grid">'
    for i, ((hg,ag), prob) in enumerate(top_ht[:6]):
        cls = "skor-box rank1" if i==0 else "skor-box rank2" if i==1 else "skor-box"
        iy_html += f'<div class="{cls}"><div class="sb-score">{hg}–{ag}</div><div class="sb-pct">%{round(prob,1)}</div></div>'
    iy_html += "</div></div>"
    st.markdown(iy_html, unsafe_allow_html=True)

    st.markdown('<div class="combo-panel"><div class="combo-title">İY/MS KOMBİNASYONLARI — 9 Senaryo</div>',
                unsafe_allow_html=True)
    combo_html = '<div class="combo-grid">'
    combo_descs = {
        "1/1":f"İY {h} önde kalır","X/1":f"İY ber → MS {h}","2/1":f"2/1 Dönüş",
        "1/X":f"İY {h} → ber MS","X/X":"Her iki yarı ber.",f"2/X":f"İY {a} → ber MS",
        "1/2":"1/2 Dönüş",f"X/2":f"İY ber → MS {a}",f"2/2":f"İY {a} önde kalır",
    }
    for i, (k, v) in enumerate(stats['combos']):
        cls = "combo-cell top1" if i==0 else "combo-cell top2" if i==1 else "combo-cell top3" if i==2 else "combo-cell"
        desc = combo_descs.get(k, "")
        combo_html += f'<div class="{cls}"><div class="cc-key">{k}</div><div class="cc-pct">%{round(v,1)}</div><div class="cc-desc">{desc}</div></div>'
    combo_html += "</div></div>"
    st.markdown(combo_html, unsafe_allow_html=True)

    # Critical scores are looked up in the complete grid, not just displayed top-N lists.
    special_scores = [
        ("İY", 0, 0), ("İY", 1, 0), ("İY", 0, 1), ("İY", 1, 1),
        ("İY", 2, 0), ("İY", 0, 2), ("İY", 2, 1), ("İY", 1, 2),
        ("İY", 2, 2), ("İY", 3, 0), ("İY", 0, 3), ("İY", 3, 1),
        ("İY", 1, 3), ("İY", 3, 2), ("İY", 2, 3), ("İY", 3, 3),
        ("MS", 3, 3),
    ]
    critical_html = '<div class="skor-panel"><div class="dp-section-title">🎯 KRİTİK SKORLAR — Her maç için ayrı olasılık</div><div class="skor-grid">'
    for period, hg, ag in special_scores:
        pct = score_probability(top_ht if period == "İY" else top_ms, hg, ag)
        label = f"{period} {hg}-{ag}"
        critical_html += (
            '<div class="skor-box"><div class="sb-score">' + label +
            '</div><div class="sb-pct">%' + f'{pct:.2f}' + '</div></div>'
        )
    critical_html += '</div><div style="font-size:.78rem;color:#9ab2c8;margin-top:6px">'
    critical_html += f'İY/MS 1/2: <b>%{stats.get("rev12", 0):.2f}</b> · İY/MS 2/1: <b>%{stats.get("rev21", 0):.2f}</b> · '
    critical_html += f'Model kapsama oranı: <b>%{stats.get("coverage_pct", 0):.3f}</b>'
    critical_html += '</div></div>'
    st.markdown(critical_html, unsafe_allow_html=True)

    def _history_score_pct(period, score_text):
        if not pattern_data or pattern_data.get("n", 0) < 30:
            return "Yeterli geçmiş veri yok"
        hist_key = "ht_all_pct" if period == "İY" else "ms_all_pct"
        val = (pattern_data.get(hist_key) or {}).get(score_text)
        return f"%{val:.2f}" if val is not None else "Bu skor için oran verisi yok"

    _table_rows = []
    _added = set()
    for period, scores in (("İY", top_ht), ("MS", top_ms)):
        selected = set()
        if period == "İY":
            selected.update((h, a) for _, h, a in special_scores if _ == "İY")
        else:
            selected.update((h, a) for _, h, a in special_scores if _ == "MS")
            selected.update((h, a) for h in range(7) for a in range(7))
        # Add the most likely scores too, including scores outside the 0..6 display grid.
        selected.update((h, a) for (h, a), _pct in sorted(scores, key=lambda x: -x[1])[:12])
        score_map = dict(scores)
        for hg, ag in sorted(selected, key=lambda pair: (-score_map.get(pair, 0.0), pair[0] + pair[1], pair[0])):
            pct = float(score_map.get((hg, ag), 0.0))
            is_high_score = (hg + ag >= 4)
            category = "SÜRPRİZ" if is_high_score or (period == "İY" and (hg, ag) in {(2, 1), (1, 2), (2, 2)}) else "NORMAL"
            score_txt = f"{hg}-{ag}"
            hist_val = _history_score_pct(period, score_txt)
            _table_rows.append({
                "Dönem": period, "Skor": score_txt,
                "Model olasılığı (%)": round(pct, 3),
                "Geçmiş benzer maç (%)": hist_val,
                "Piyasa oranı": "Oran verisi yok",
                "Kategori": category,
            })
    with st.expander("📊 Tam skor olasılık tabloları (İY kritik skorlar + MS 0-0–6-6)", expanded=False):
        st.caption("Model yüzdesi Poisson/yarı-birleşik dağılımdan gelir. Geçmiş yüzdesi yalnızca en az 30 gerçek, benzer oranlı maç varsa gösterilir; kesin skor oranı kaynağı olmadığı için oran uydurulmaz.")
        if _table_rows:
            st.dataframe(pd.DataFrame(_table_rows), use_container_width=True, hide_index=True)

    rev21_m = stats['rev21']; rev21_h = h2h.get('rev21_pct',0)
    rev12_m = stats['rev12']; rev12_h = h2h.get('rev12_pct',0)
    hot21 = rev21_m > 10 or rev21_h > 20
    hot12 = rev12_m > 10 or rev12_h > 20
    def _find_sec(secs_dict, *keywords):
        for k, v in secs_dict.items():
            k_norm = k.upper().replace("İ","I").replace("Ö","O").replace("Ü","U").replace("Ş","S").replace("Ç","C").replace("/","").replace("-","")
            if all(kw.upper() in k_norm for kw in keywords):
                return v
        return ""
    import re as _re21
    _donus_full = _find_sec(secs, "DON")
    _m21 = _re21.search(r'2/1.*?(?=\*\*1/2|\Z)', _donus_full, _re21.S|_re21.I) if _donus_full else None
    _m12 = _re21.search(r'1/2.*',               _donus_full, _re21.S|_re21.I) if _donus_full else None
    d21_txt = " ".join((_m21.group(0) if _m21 else _find_sec(secs,"2","1","DON")).split()[:80])
    d12_txt = " ".join((_m12.group(0) if _m12 else _find_sec(secs,"1","2","DON")).split()[:80])

    def _donus_card(title, explain, model_pct, h2h_pct, h2h_n, h2h_total,
                    team1_lbl, team1_pct, team1_color,
                    team2_lbl, team2_pct,
                    extra_text, is_hot, hot_color):
        card_cls = "donus-card hot21" if is_hot and "2/1" in title else "donus-card hot12" if is_hot else "donus-card"
        title_color = hot_color if is_hot else "#1a3050"
        model_color = hot_color if is_hot else "#3a5570"
        h2h_color   = hot_color if h2h_pct > 15 else "#3a5570"
        t1_color    = "#34d399" if team1_pct >= 60 else "#3a5570"
        extra_div   = f'<div style="font-size:.78rem;color:#a8c4d8;margin-top:6px;line-height:1.5;padding-top:6px;border-top:1px solid #0a1e30">{extra_text}</div>' if extra_text else ""
        return f"""<div class="{card_cls}">
  <div class="dc-title" style="color:{title_color}">{title}</div>
  <div class="dc-explain">{explain}</div>
  <div class="donus-row">
    <div class="dr-lbl">Model İhtimali</div>
    <div class="dr-v" style="color:{model_color}">%{model_pct}</div>
  </div>
  <div class="donus-row">
    <div class="dr-lbl">H2H Tarihsel</div>
    <div class="dr-v" style="color:{h2h_color}">%{h2h_pct} ({h2h_n}/{h2h_total} maç)</div>
  </div>
  <div class="donus-row">
    <div class="dr-lbl">{team1_lbl}</div>
    <div class="dr-v" style="color:{t1_color}">%{team1_pct}</div>
  </div>
  <div class="donus-row">
    <div class="dr-lbl">{team2_lbl}</div>
    <div class="dr-v" style="color:#6b7280">%{team2_pct}</div>
  </div>
  {extra_div}
</div>"""

    card21 = _donus_card(
        title   = "2/1 DÖNÜŞ" + (" 🔥" if hot21 else ""),
        explain = f'İY: <b style="color:#f87171">{a}</b> önde → MS: <b style="color:#60a5fa">{h}</b> kazanır',
        model_pct=rev21_m, h2h_pct=rev21_h,
        h2h_n=h2h.get("rev21",0), h2h_total=h2h.get("n",0),
        team1_lbl=f"{h} 2Y Gol Yükü", team1_pct=fv(hf,"st_pct",55), team1_color="#fbbf24",
        team2_lbl=f"{a} İY Gol Yükü", team2_pct=fv(af,"ht_pct",45),
        extra_text=d21_txt, is_hot=hot21, hot_color="#fbbf24"
    )
    card12 = _donus_card(
        title   = "1/2 DÖNÜŞ" + (" 🔥" if hot12 else ""),
        explain = f'İY: <b style="color:#60a5fa">{h}</b> önde → MS: <b style="color:#f87171">{a}</b> kazanır',
        model_pct=rev12_m, h2h_pct=rev12_h,
        h2h_n=h2h.get("rev12",0), h2h_total=h2h.get("n",0),
        team1_lbl=f"{a} 2Y Gol Yükü", team1_pct=fv(af,"st_pct",55), team1_color="#c4b5fd",
        team2_lbl=f"{h} İY Gol Yükü", team2_pct=fv(hf,"ht_pct",45),
        extra_text=d12_txt, is_hot=hot12, hot_color="#c4b5fd"
    )
    st.markdown(
        f'<div class="donus-panel"><div class="dp-section-title">DÖNÜŞ ANALİZİ</div>'
        f'<div class="donus-grid">{card21}{card12}</div></div>',
        unsafe_allow_html=True
    )

    # ── VALUE + SÜRPRİZ SENTEZİ ── model + GERÇEK geçmiş-maç pattern
    # (football-data.co.uk sezon verisi, min 30 örneklem) + piyasa (varsa
    # gerçek oran) birlikte değerlendirilir. Yetersiz veri varsa zorlanmaz.
    def _value_surprise_box(combo_key, title, model_pct):
        pat_n = pattern_data.get("n", 0) if pattern_data else 0
        if not pattern_data or pat_n < 30:
            return (f'<div style="background:#0a1320;border:1px dashed #2a3a4a;border-radius:8px;'
                    f'padding:.5rem .8rem;font-size:.78rem;color:#9ab2c8">'
                    f'💣 {title} — yeterli geçmiş-pattern örneklemi yok ({pat_n} maç < 30 eşik), '
                    f'sürpriz zorlanmıyor.</div>')
        pat_pct = pattern_data.get("trn_pct", {}).get(combo_key, None)
        if pat_pct is None:
            return (f'<div style="background:#0a1320;border:1px dashed #2a3a4a;border-radius:8px;'
                    f'padding:.5rem .8rem;font-size:.78rem;color:#9ab2c8">'
                    f'💣 {title} — bu kombinasyon geçmiş {pat_n} maçlık pattern verisinde görülmedi.</div>')
        return f"""
<div style="background:#0e0900;border:1px solid #b45309;border-radius:8px;padding:.6rem .9rem">
  <div style="font-size:.78rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
  color:#f5a623;margin-bottom:4px">💣 SÜRPRİZ SENARYO — İY/MS {combo_key}</div>
  <div style="font-size:.72rem;color:#a8c4d8;line-height:1.7">
    Benzer gerçek oranlı maçlar ({pat_n}): <b>%{pat_pct}</b><br>
    Matematiksel model: <b>%{model_pct:.2f}</b><br>
    İY/MS pazar oranı verisi yok — değer avantajı hesaplanmadı.
  </div>
</div>"""

    st.markdown(
        f'<div class="donus-panel" style="display:grid;grid-template-columns:1fr 1fr;gap:9px">'
        f'{_value_surprise_box("2/1", "2/1 SÜRPRİZ", rev21_m)}'
        f'{_value_surprise_box("1/2", "1/2 SÜRPRİZ", rev12_m)}'
        f'</div>', unsafe_allow_html=True
    )

    def _build_iy_scores(hform, aform, ht_top):
        # Probabilities already include form through xG; do not blend raw frequencies again.
        return [{"score": f"{h}-{a}", "pct": str(round(float(pct), 2)), "why": "Poisson HT modeli"}
                for (h, a), pct in sorted(ht_top, key=lambda x: -x[1])[:8]]

    def _build_ms_scores(hform, aform, ms_top):
        return [{"score": f"{h}-{a}", "pct": str(round(float(pct), 2)), "why": "HT + 2Y birleşik model"}
                for (h, a), pct in sorted(ms_top, key=lambda x: -x[1])[:10]]

    iy_scores_combined = _build_iy_scores(hf, af, top_ht)
    ms_scores_combined = _build_ms_scores(hf, af, top_ms)

    if iy_scores_combined:
        st.markdown("""
<div class="skor-panel">
  <div class="dp-section-title">📊 MODEL SKOR DAĞILIMI — Poisson + Formdan türetilen xG</div>
""", unsafe_allow_html=True)
        cols_i = st.columns(len(iy_scores_combined[:6]))
        for col, sc in zip(cols_i, iy_scores_combined[:6]):
            with col:
                st.markdown(f"""
<div style="background:#111f35;border:1px solid #1c2e44;border-radius:6px;padding:6px 3px;text-align:center">
  <div style="font-size:1rem;font-weight:800;color:#a8c4d8;font-family:JetBrains Mono,monospace">{sc['score']}</div>
  <div style="font-size:.78rem;color:#9ab2c8">%{sc['pct']}</div>
  <div style="font-size:.78rem;color:#8fa9c1">{sc['why'][:25]}</div>
</div>""", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)

    if ms_scores_combined:
        st.markdown("""
<div class="skor-panel">
  <div class="dp-section-title">📊 MS MODEL SKOR DAĞILIMI — İlk yarı + ikinci yarı</div>
""", unsafe_allow_html=True)
        cols_m = st.columns(len(ms_scores_combined[:8]))
        for col, sc in zip(cols_m, ms_scores_combined[:8]):
            with col:
                st.markdown(f"""
<div style="background:#111f35;border:1px solid #1c2e44;border-radius:6px;padding:6px 3px;text-align:center">
  <div style="font-size:1rem;font-weight:800;color:#a8c4d8;font-family:JetBrains Mono,monospace">{sc['score']}</div>
  <div style="font-size:.78rem;color:#9ab2c8">%{sc['pct']}</div>
  <div style="font-size:.78rem;color:#8fa9c1">{sc['why'][:25]}</div>
</div>""", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)

    skor   = preds.get("SKOR","")

    # ── GERÇEK KRİTER BAZLI TAVSİYELER (LLM metnine değil, hesaplanan
    #    skora dayanır — bkz. classify_confidence()) ──
    ranked_picks = build_confidence_ranked_picks(stats, odds_analysis, hf, af, h2h, h, a, pattern_data=pattern_data)
    top_pick   = ranked_picks[0] if ranked_picks else None
    alt_pick   = next((p for p in ranked_picks[1:] if p["label"] != top_pick["label"]), None) if top_pick else None
    risky_pick = next((p for p in reversed(ranked_picks) if p["label"] == "YÜKSEK RİSK"), None)

    tav_html = '<div class="tahmin-panel"><div class="dp-section-title">PROFESYONEL TAVSİYELER — Kural Bazlı</div>'
    if top_pick and top_pick["label"] == "GÜÇLÜ":
        tav_html += f"""
<div class="pred-card banko">
  <div class="pred-icon">{top_pick['emoji']}</div>
  <div class="pred-body">
    <div class="pt">GÜÇLÜ TERCİH ({top_pick['score']}/{top_pick['of']} kriter sağlandı)</div>
    <div class="pp">{top_pick['market']} — %{top_pick['pct']:.0f}</div>
    <div class="pw">{' · '.join(top_pick['reasons'])}</div>
  </div>
</div>"""
    else:
        tav_html += """
<div class="pred-card orta">
  <div class="pred-icon">⚪</div>
  <div class="pred-body">
    <div class="pt">GÜÇLÜ TERCİH YOK</div>
    <div class="pp">Bu maçta hiçbir market yeterli kriteri karşılamıyor — zorla banko önerilmiyor.</div>
  </div>
</div>"""
    if alt_pick:
        tav_html += f"""
<div class="pred-card orta">
  <div class="pred-icon">{alt_pick['emoji']}</div>
  <div class="pred-body">
    <div class="pt">{alt_pick['label']} ({alt_pick['score']}/{alt_pick['of']} kriter)</div>
    <div class="pp">{alt_pick['market']} — %{alt_pick['pct']:.0f}</div>
    <div class="pw">{' · '.join(alt_pick['reasons'])}</div>
  </div>
</div>"""
    if risky_pick:
        tav_html += f"""
<div class="pred-card risky">
  <div class="pred-icon">{risky_pick['emoji']}</div>
  <div class="pred-body">
    <div class="pt">YÜKSEK RİSK (sürpriz olasılığı)</div>
    <div class="pp">{risky_pick['market']} — %{risky_pick['pct']:.0f}</div>
    <div class="pw">{' · '.join(risky_pick['reasons'])}</div>
  </div>
</div>"""
    _ai_summary = preds.get("BANKO") or preds.get("ORTA") or ""
    if _ai_summary:
        tav_html += f"""
<div style="background:#0a1320;border:1px dashed #2a3a4a;border-radius:8px;
padding:.5rem .8rem;margin-top:6px;font-size:.78rem;color:#9ab2c8">
  🤖 <b>AI yorumu (referans amaçlı, kriter doğrulamasına dahil değil):</b> {_ai_summary[:180]}
</div>"""
    if skor:
        tav_html += f"""
<div class="pred-card skor">
  <div class="pred-icon">🎯</div>
  <div class="pred-body">
    <div class="pt">SKOR TAHMİNİ (AI yorumu — referans)</div>
    <div class="pp">{skor[:120]}</div>
  </div>
</div>"""

    # ── GERÇEK SKOR HESABI: Poisson + (varsa) gerçek geçmiş-maç pattern
    #    dağılımı ağırlıklı ortalaması. LLM metnine bağımlı değil. ──
    final_scores = compute_final_score_pick(top_ms, top_ht, pattern_data, min_pattern_n=30)
    ms_top_pick  = final_scores["ms"][0] if final_scores["ms"] else None
    ht_top_pick  = final_scores["ht"][0] if final_scores["ht"] else None
    surprise     = compute_surprise_score(final_scores["ms"])
    surprise_scenarios = build_surprise_scenarios(top_ms, top_ht, stats)
    banko_pick = next((p for p in ranked_picks if p.get("label") == "GÜÇLÜ"), None)
    normal_combo = stats.get("combos", [])[0] if stats.get("combos") else None
    normal_rows = []
    if ht_top_pick:
        normal_rows.append((f"İY {ht_top_pick['score']}", float(ht_top_pick['pct'])))
    if ms_top_pick:
        normal_rows.append((f"MS {ms_top_pick['score']}", float(ms_top_pick['pct'])))
    if normal_combo:
        normal_rows.append((f"İY/MS {normal_combo[0]}", float(normal_combo[1])))

    ms_s = ms_top_pick["score"] if ms_top_pick else "?"
    iy_s = ht_top_pick["score"] if ht_top_pick else "?"
    ms_pct_disp = f"{ms_top_pick['pct']:.0f}" if ms_top_pick else "0"
    ht_pct_disp = f"{ht_top_pick['pct']:.0f}" if ht_top_pick else "0"
    _pattern_note = (
        f"Model olasılığı %{ms_top_pick['poisson_pct']:.2f}; tarihsel benzer-oran sıklıkları tabloda ayrı gösterilir "
        f"({final_scores['ms_pattern_n']} geçerli geçmiş maç)."
        if ms_top_pick and final_scores["ms_pattern_n"] >= 30
        else (f"Model olasılığı tarihsel yüzdelerle birleştirilmedi; yeterli geçmiş örneklem yok "
              f"({final_scores['ms_pattern_n']} maç)." if ms_top_pick else "Model verisi yok.")
    )

    tav_html += f"""
<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px">
  <div style="background:#08050f;border:1px solid #4c1d95;border-radius:10px;
  padding:12px;text-align:center">
    <div style="font-size:.78rem;color:#6d28d9;font-weight:700;
    letter-spacing:.1em;text-transform:uppercase;margin-bottom:6px">🕐 İLK YARI ANA TAHMİN</div>
    <div style="font-size:2rem;font-weight:800;color:#c4b5fd;
    font-family:'JetBrains Mono',monospace">{iy_s}</div>
    <div style="font-size:.78rem;color:#9ab2c8;margin-top:2px">%{ht_pct_disp}</div>
  </div>
  <div style="background:#040f09;border:1px solid #065f46;border-radius:10px;
  padding:12px;text-align:center">
    <div style="font-size:.78rem;color:#059669;font-weight:700;
    letter-spacing:.1em;text-transform:uppercase;margin-bottom:6px">🏁 MAÇ SONU ANA TAHMİN</div>
    <div style="font-size:2rem;font-weight:800;color:#34d399;
    font-family:'JetBrains Mono',monospace">{ms_s}</div>
    <div style="font-size:.78rem;color:#9ab2c8;margin-top:2px">%{ms_pct_disp}</div>
  </div>
</div>
<div style="font-size:.78rem;color:#8fa9c1;margin-top:4px;padding:4px 2px">{_pattern_note}</div>"""

    if surprise:
        _surprise_hist = (f"tarihsel benzer maç %{surprise['pattern_pct']:.2f}"
                          if surprise.get("pattern_pct") is not None
                          else "tarihsel skor örneklemi yeterli değil")
        tav_html += f"""
<div class="pred-card skor" style="margin-top:6px">
  <div class="pred-icon">💣</div>
  <div class="pred-body">
    <div class="pt">SÜRPRİZ SKOR (model olasılığı)</div>
    <div class="pp">{surprise['score']} — %{surprise['pct']:.2f}</div>
    <div class="pw">Model olasılığı %{surprise['poisson_pct']:.2f}; {_surprise_hist}. Tarihsel sıklık model olasılığına eklenmemiştir.</div>
  </div>
</div>"""
    else:
        tav_html += """
<div style="font-size:.78rem;color:#9ab2c8;padding:6px 2px">
  💣 Sürpriz skor için yeterli veri desteği yok — zorla gösterilmiyor.
</div>"""

    # ── İSTENEN 3 KATEGORİ: BANKO / NORMAL / SÜRPRİZ ──
    banko_body = (
        f"<b>{banko_pick['market']}</b> — %{banko_pick['pct']:.2f}" +
        (f" · Gerçek oran: {banko_pick['odds']:.2f}" if banko_pick.get("odds") is not None else " · Oran verisi yok") +
        (f" · Model-piyasa farkı: {banko_pick['value_edge_pct']:+.2f} yüzde puan" if banko_pick.get("value_edge_pct") is not None else "") +
        "<br><span style='color:#9ab2c8'>Model eşiği ve form örneklemi yeterli. Yine de garanti anlamına gelmez.</span>"
        if banko_pick else
        "<b>Banko yok — yeterli güven bulunamadı.</b><br><span style='color:#9ab2c8'>Olasılık, örneklem veya model kapsamı eşiği karşılanmadı.</span>"
    )
    normal_body = "<br>".join(f"<b>{label}</b> — %{pct:.2f}" for label, pct in normal_rows) or "Model verisi yetersiz; normal skor senaryosu üretilmedi."
    if surprise_scenarios:
        surprise_body = "<br>".join(
            f"<b>{c['label']}</b> — %{c['pct']:.2f} <span style='color:#9ab2c8'>· oran verisi yok · {c['reason']}</span>"
            for c in surprise_scenarios[:3]
        )
    else:
        surprise_body = "Yeterli olasılık eşiğini geçen sürpriz senaryo bulunamadı; skorlar zorlanmadı."
    tav_html += f"""
<div class="tahmin-panel" style="margin-top:8px">
  <div class="dp-section-title">AYRI TAHMİN KATEGORİLERİ — Olasılık tabanlı</div>
  <div class="pred-card banko"><div class="pred-icon">🟢</div><div class="pred-body"><div class="pt">BANKO</div><div class="pp">{banko_body}</div></div></div>
  <div class="pred-card orta"><div class="pred-icon">🟡</div><div class="pred-body"><div class="pt">NORMAL</div><div class="pp">{normal_body}</div><div class="pw">Modelin en olası ilk yarı, maç sonu ve İY/MS senaryoları.</div></div></div>
  <div class="pred-card risky"><div class="pred-icon">💣</div><div class="pred-body"><div class="pt">SÜRPRİZ — EN FAZLA 3 SENARYO</div><div class="pp">{surprise_body}</div><div class="pw">Bu olasılıklar model tahminidir; oran verisi yoksa değer avantajı iddia edilmez.</div></div></div>
</div>"""

    # ── NİHAİ TAHMİN ÖZETİ (tamamen hesaplanan verilerden) ──
    _final_risk = top_pick["label"] if top_pick else "YÜKSEK RİSK"
    _en_guclu = f"{top_pick['market']} (%{top_pick['pct']:.0f})" if top_pick else "Yok"
    _ikinci = f"{alt_pick['market']} (%{alt_pick['pct']:.0f})" if alt_pick else "Yok"
    rev21_v = stats.get("rev21", 0); rev12_v = stats.get("rev12", 0)
    tav_html += f"""
<div style="background:#0a1320;border:1px solid #1c2e44;border-radius:9px;
padding:.7rem .9rem;margin-top:10px">
  <div style="font-size:.78rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
  color:#00e5a0;margin-bottom:6px">🎯 NİHAİ TAHMİN</div>
  <div style="font-size:.72rem;color:#a8c4d8;line-height:1.9">
    Maç Sonu: <b style="color:#34d399">{ms_s}</b> &nbsp;·&nbsp;
    İlk Yarı: <b style="color:#c4b5fd">{iy_s}</b> &nbsp;·&nbsp;
    Sürpriz: <b style="color:#f5a623">{surprise['score'] if surprise else 'yok'}</b><br>
    En Güçlü Bahis: <b style="color:#3ecf7a">{_en_guclu}</b><br>
    İkinci Güçlü Bahis: <b style="color:#4c9eff">{_ikinci}</b><br>
    İY/MS 2/1 Riski: <b>%{rev21_v:.1f}</b> &nbsp;·&nbsp; İY/MS 1/2 Riski: <b>%{rev12_v:.1f}</b><br>
    Genel Risk: <b>{_final_risk}</b>
  </div>
</div>"""
    tav_html += "</div>"
    st.markdown(tav_html, unsafe_allow_html=True)

    analiz_text = ""
    for k, v in secs.items():
        k_norm = k.replace("İ","I").replace("Ş","S").replace("Ü","U").replace("Ö","O").replace("Ç","C")
        if any(x in k_norm for x in ["GENEL MAC", "GENEL MAÇ", "GENEL ANALIZ", "SON YORUM", "PROFESYONEL SON", "PROFESYONEL MAC"]):
            analiz_text = v; break
    if not analiz_text:
        for k, v in secs.items():
            if "ANALIZ" in k.replace("İ","I").replace("Ş","S").replace("Ü","U").replace("Ö","O").replace("Ç","C"):
                analiz_text = v; break
    if analiz_text:
        st.markdown(f"""
<div class="analiz-panel">
  <div class="analiz-title">📋 MAÇ ANALİZİ</div>
  <div class="analiz-text">{analiz_text[:600]}</div>
</div>
""", unsafe_allow_html=True)

    st.markdown('<div class="disclaimer">⚠️ DISCLAIMER — İstatistikler bilgilendirme amaçlıdır. Kesinlik içermez.</div>',
                unsafe_allow_html=True)

    st.markdown("</div>", unsafe_allow_html=True)
    st.download_button("⬇️ Tam Analizi İndir (.txt)", data=analysis_text,
                       file_name=f"{h}_vs_{a}_{sel_date}.txt",
                       mime="text/plain", key=f"dl_{h}_{a}_{match.get('id', '')}")

# ══════════════════════════════════════════════════════════════════
# SESSION STATE
# ══════════════════════════════════════════════════════════════════
for k in ["matches","mdata","analyses","patterns"]:
    if k not in st.session_state:
        st.session_state[k] = [] if k=="matches" else {}

for k in ["live_matches","live_analyses","live_stats_cache"]:
    if k not in st.session_state:
        st.session_state[k] = {}

# ══════════════════════════════════════════════════════════════════
# CANLI MAÇ MODU
# ══════════════════════════════════════════════════════════════════
if app_mode == "🔴 Canlı Maçlar":

    st.markdown("""
<div class="live-header" style="margin-bottom:.8rem">
  <div class="live-dot"></div>
  <span class="live-badge">CANLI ANALİZ</span>
  <span class="live-title">Gerçek Zamanlı Gol Bahis Rehberi</span>
</div>""", unsafe_allow_html=True)

    lc1, lc2, lc3, lc4 = st.columns([2,2,2,2])
    with lc1:
        _live_opts = {"Tüm Ligler": None}
        _live_opts.update({f"{_TR_COUNTRY.get(x['country'], x['country'])} · {x['name']}": x["key"]
                           for x in _CURATED_LEAGUE_SPECS})
        live_league = st.selectbox("Lig", list(_live_opts), key="live_league_sel")
    with lc2:
        live_refresh_btn = st.button("🔄 Maçları Çek/Yenile", type="primary", use_container_width=True, key="live_refresh")
    with lc3:
        live_analyze_all_btn = st.button("🤖 Tümünü Analiz Et", use_container_width=True, key="live_all")
    with lc4:
        live_auto = st.checkbox("⚡ 60sn otomatik yenile", value=False, key="live_auto_refresh")

    st.divider()

    if live_refresh_btn or live_auto:
        with st.spinner("📡 Canlı maçlar çekiliyor..."):
            live_ms = live_matches_all(_live_opts[live_league])

        current_live_ids = {lm["id"] for lm in live_ms}
        for sid in [k for k in st.session_state["live_matches"] if k not in current_live_ids]:
            st.session_state["live_matches"].pop(sid, None)
            st.session_state["live_analyses"].pop(sid, None)

        if not live_ms:
            st.info("🔴 Şu anda hedef liglerde oynanan maç bulunamadı.")
            with st.expander("Kaynak durumu"):
                st.text(_provider_diagnostic_text())
        else:
            st.success(f"✅ {len(live_ms)} canlı maç")
            for lm in live_ms:
                if lm.get("status","") not in ("IN_PLAY","PAUSED"):
                    continue
                lid  = lm["id"]
                lhid = lm["homeTeam"]["id"]
                laid = lm["awayTeam"]["id"]
                fk   = f"live_form_{lhid}_{laid}"
                if fk not in st.session_state:
                    hff, aff, h2hf = live_match_context(lm)
                    st.session_state[fk] = (hff, aff, h2hf)
                else:
                    hff, aff, h2hf = st.session_state[fk]
                st.session_state["live_matches"][lid] = {"match": lm, "hf": hff, "af": aff, "h2h": h2hf}

    if live_analyze_all_btn and st.session_state["live_matches"]:
        total = len(st.session_state["live_matches"])
        bar   = st.progress(0)
        for idx, (lid, ld) in enumerate(st.session_state["live_matches"].items()):
            lm   = ld["match"]
            lhn  = lm["homeTeam"]["name"]
            lan  = lm["awayTeam"]["name"]
            lhsc = lm.get("score",{}).get("fullTime",{}).get("home") or 0
            lasc = lm.get("score",{}).get("fullTime",{}).get("away") or 0
            ht_h = lm.get("score",{}).get("halfTime",{}).get("home") or 0
            ht_a = lm.get("score",{}).get("halfTime",{}).get("away") or 0
            try:
                minute_int = calc_live_minute(lm)
            except:
                minute_int = 45
            bar.progress((idx) / total, text=f"({idx+1}/{total}) {lhn} – {lan}")
            lstats, _src, _have = live_feed(lm)
            lp_    = align_live(calc_live_goal_probability(lstats, minute_int, lhsc, lasc, ld["hf"], ld["af"], league_code=_live_code(lm)), lm, lstats, _have, ld["hf"], ld["af"])
            prompt = build_live_prompt(lhn, lan, minute_int, lhsc, lasc, ht_h, ht_a, lstats, lp_, ld["hf"], ld["af"], ld["h2h"], league_code=_live_code(lm))
            st.session_state["live_analyses"][lid] = groq_call(prompt)
            if idx < total - 1:
                time.sleep(5)
        bar.progress(1.0); time.sleep(.3); bar.empty()
        st.success("✅ Tüm analizler hazır!")
        st.rerun()

    if not st.session_state["live_matches"]:
        st.markdown("""
<div style="background:#0d1829;border:1px solid #1c2e44;border-radius:10px;
padding:2rem;text-align:center;color:#9ab2c8;font-size:.82rem">
  🔴 <b style="color:#d0dce8">Canlı Maçları Çek</b> butonuna bas, ardından <b style="color:#d0dce8">Tümünü Analiz Et</b>
</div>""", unsafe_allow_html=True)
    else:
        def _confidence_score(analysis_text):
            if not analysis_text: return 0
            import re as _re
            vals = _re.findall(r'GÜVENİLİRLİK\s*:\s*(\w+)', analysis_text, _re.I)
            score = 0
            for v in vals:
                v = v.upper()
                if "YÜKSEK" in v: score += 3
                elif "ORTA"  in v: score += 2
                elif "DÜŞÜK" in v: score += 1
            return score

        sorted_matches = sorted(
            st.session_state["live_matches"].items(),
            key=lambda x: _confidence_score(st.session_state["live_analyses"].get(x[0], "")),
            reverse=True
        )

        all_picks = []
        for lid, ld in sorted_matches:
            lm_   = ld["match"]
            lhsc_ = lm_.get("score",{}).get("fullTime",{}).get("home") or 0
            lasc_ = lm_.get("score",{}).get("fullTime",{}).get("away") or 0
            min_  = calc_live_minute(lm_)
            lstat_, _src, _have = live_feed(lm_)
            lc_    = _live_code(lm_)
            lp_    = align_live(calc_live_goal_probability(lstat_, min_, lhsc_, lasc_, ld["hf"], ld["af"], league_code=lc_), lm_, lstat_, _have, ld["hf"], ld["af"])
            _sk=_ODDS_API_CURATED_SPORTS.get(lm_.get("_curated_key"))
            _lo=get_live_match_odds(ODDS_API_KEY_DEFAULT,_sk,lm_["homeTeam"]["name"],lm_["awayTeam"]["name"]) if _sk else None
            _live_bets = _get_all_bets(lp_, lm_["homeTeam"]["name"], lm_["awayTeam"]["name"],
                                        lhsc_, lasc_, ld["hf"], ld["af"], league_code=lc_, live_odds=_lo)
            for bp in _live_bets[:2]:
                all_picks.append({
                    "lid": lid, "lm": lm_, "lp": lp_,
                    "match": f"{lm_['homeTeam']['name']} vs {lm_['awayTeam']['name']}",
                    "score": f"{lhsc_}–{lasc_}",
                    "minute": min_,
                    **bp
                })

        all_picks.sort(key=lambda x: (-x["prob"], x["priority"]))
        top_pick = all_picks[0] if all_picks else None

        if top_pick:
            banner_items = all_picks[:4]
            items_html = ""
            for i, bp in enumerate(banner_items):
                prob_color = "#3ecf7a" if bp["prob"] >= 75 else "#f5a623"
                border_color = "#3ecf7a" if i == 0 else "#1c2e44"
                bg_color = "#04180a" if i == 0 else "#0d1829"
                items_html += f"""
<div style="background:{bg_color};border:1px solid {border_color};border-radius:9px;
padding:.7rem 1rem;display:flex;align-items:center;gap:10px">
  <div style="flex:1">
    <div style="font-size:.9rem;font-weight:800;color:#d0dce8;
    font-family:JetBrains Mono,monospace">{bp['market']}</div>
    <div style="font-size:.78rem;color:#9ab2c8;margin-top:2px">
      {bp['match']} · {bp['score']} · {bp['minute']}'
    </div>
    <div style="font-size:.78rem;color:#7a9ab8;margin-top:1px">{bp.get('why','')}</div>
  </div>
  <div style="background:{prob_color};color:#04180a;font-size:.72rem;font-weight:800;
  padding:4px 10px;border-radius:5px;white-space:nowrap">%{bp['prob']:.0f}</div>
</div>"""

            st.markdown(f"""
<div style="background:#09101e;border:2px solid #3ecf7a;border-radius:12px;
padding:1rem 1.2rem;margin-bottom:1rem">
  <div style="font-size:.78rem;font-weight:800;letter-spacing:.15em;color:#3ecf7a;
  text-transform:uppercase;margin-bottom:8px;display:flex;align-items:center;gap:6px">
    En yüksek olasılıklı canlı seçenekler — oranı kontrol edilmedi
  </div>
  <div style="display:flex;flex-direction:column;gap:6px">
    {items_html}
  </div>
</div>""", unsafe_allow_html=True)

        for lid, ld in sorted_matches:
            lm   = ld["match"]
            lhn  = lm["homeTeam"]["name"]
            lan  = lm["awayTeam"]["name"]
            lhsc = lm.get("score",{}).get("fullTime",{}).get("home") or 0
            lasc = lm.get("score",{}).get("fullTime",{}).get("away") or 0
            lmin = calc_live_minute(lm)
            done = lid in st.session_state["live_analyses"]
            cscore = _confidence_score(st.session_state["live_analyses"].get(lid,""))

            conf_badge = "🟢 YÜKSEK" if cscore >= 6 else ("🟡 ORTA" if cscore >= 3 else ("🔴 DÜŞÜK" if done else ""))

            with st.expander(
                f"🔴 {lhn} {lhsc}–{lasc} {lan}  ·  {lmin}'  ·  {lm.get('_curated_league_name', '')}  {conf_badge}",
                expanded=True
            ):
                live_stats, _src, _have = live_feed(lm)
                render_live_outlook(lm, live_stats, _src, _have, ld["hf"], ld["af"])

                try:
                    minute_int = _safe_minute(lmin)
                except:
                    minute_int = 45

                ht_h = lm.get("score",{}).get("halfTime",{}).get("home") or 0
                ht_a = lm.get("score",{}).get("halfTime",{}).get("away") or 0

                lp = align_live(calc_live_goal_probability(live_stats, minute_int, lhsc, lasc, ld["hf"], ld["af"], league_code=_live_code(lm)), lm, live_stats, _have, ld["hf"], ld["af"])

                if done:
                    atxt = st.session_state["live_analyses"][lid]

                    lc_tmp = _live_code(lm)
                    auto_pick = auto_best_bet(lp, lhn, lan, lhsc, lasc, ld["hf"], ld["af"], league_code=lc_tmp)
                    groq_pick = _extract_simdi_al(atxt)
                    if groq_pick and groq_pick.get("market"):
                        if auto_pick and auto_pick["market"] != groq_pick["market"]:
                            st.markdown(f"""
<div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-bottom:.6rem">
  <div style="background:#04180a;border:1px solid #3ecf7a;border-radius:8px;padding:.55rem .9rem">
    <div style="font-size:.78rem;color:#3ecf7a;font-weight:700;text-transform:uppercase;margin-bottom:2px">📊 Model</div>
    <div style="font-size:.85rem;font-weight:800;color:#d0dce8;font-family:JetBrains Mono,monospace">{auto_pick['market']}</div>
    <div style="font-size:.78rem;color:#9ab2c8">%{auto_pick['prob']:.0f} · {auto_pick.get('why','')[:50]}</div>
  </div>
  <div style="background:#060f20;border:1px solid #1d4ed8;border-radius:8px;padding:.55rem .9rem">
    <div style="font-size:.78rem;color:#4c9eff;font-weight:700;text-transform:uppercase;margin-bottom:2px">🤖 AI</div>
    <div style="font-size:.85rem;font-weight:800;color:#d0dce8;font-family:JetBrains Mono,monospace">{groq_pick['market']}</div>
    <div style="font-size:.78rem;color:#9ab2c8">{groq_pick.get('why','')[:60]}</div>
  </div>
</div>""", unsafe_allow_html=True)
                    lc_tmp2 = _live_code(lm)
                    _sk2=_ODDS_API_CURATED_SPORTS.get(lm.get("_curated_key"))
                    _lo2=get_live_match_odds(ODDS_API_KEY_DEFAULT,_sk2,lhn,lan) if _sk2 else None
                    all_auto = _get_all_bets(lp, lhn, lan, lhsc, lasc, ld["hf"], ld["af"], league_code=lc_tmp2, live_odds=_lo2)
                    if all_auto:
                        rows_html = ""
                        for bp in all_auto[:5]:
                            pc = bp["prob"]
                            pcolor = "#3ecf7a" if pc >= 72 else ("#f5a623" if pc >= 58 else "#a8c4d8")
                            rows_html += (
                                f'<div style="display:flex;align-items:center;gap:8px;'
                                f'padding:5px 0;border-bottom:1px solid #1c2e44">'
                                f'<div style="font-size:.82rem;font-weight:700;color:#d0dce8;'
                                f'font-family:JetBrains Mono,monospace;flex:1">{bp["market"]}</div>'
                                f'<div style="font-size:.78rem;color:#9ab2c8;flex:2">{bp.get("why","")}</div>'
                                f'<div style="background:{pcolor};color:#04180a;font-size:.72rem;'
                                f'font-weight:800;padding:3px 10px;border-radius:4px;white-space:nowrap">'
                                f'%{pc:.0f}</div></div>'
                            )
                        st.markdown(
                            f'<div style="background:#09101e;border:1px solid #1c2e44;'
                            f'border-radius:8px;padding:.7rem 1rem;margin-bottom:.6rem">'
                            f'<div style="font-size:.78rem;font-weight:700;letter-spacing:.12em;'
                            f'text-transform:uppercase;color:#9ab2c8;margin-bottom:6px">'
                            f'🎯 Tavsiyeler — Olasılığa Göre</div>'
                            + rows_html + '</div>',
                            unsafe_allow_html=True
                        )
                    elif auto_pick:
                        st.markdown(f"""
<div style="background:#04180a;border:1px solid #3ecf7a;border-radius:8px;
padding:.6rem 1rem;margin-bottom:.6rem;display:flex;align-items:center;gap:10px">
  <span style="font-size:.78rem;font-weight:800;letter-spacing:.12em;color:#3ecf7a;text-transform:uppercase">ŞİMDİ AL</span>
  <span style="font-size:.9rem;font-weight:800;color:#d0dce8;font-family:JetBrains Mono,monospace">{auto_pick['market']}</span>
  <span style="font-size:.78rem;color:#9ab2c8;flex:1">{auto_pick.get('why','')}</span>
  <span style="background:#3ecf7a;color:#04180a;font-size:.78rem;font-weight:800;padding:3px 9px;border-radius:4px">%{auto_pick['prob']:.0f}</span>
</div>""", unsafe_allow_html=True)

                    render_live_match(lm, live_stats, lp, atxt, ld["hf"], ld["af"], ld["h2h"])

                    if st.button("🔄 Güncelle", key=f"live_upd_{lid}", use_container_width=False):
                        with st.spinner("🦙 Güncelleniyor..."):
                            prompt = build_live_prompt(lhn, lan, minute_int, lhsc, lasc, ht_h, ht_a,
                                                       live_stats, lp, ld["hf"], ld["af"], ld["h2h"], league_code=_live_code(lm))
                            st.session_state["live_analyses"][lid] = groq_call(prompt)
                        st.rerun()
                else:
                    ca, cb = st.columns([4,1])
                    with ca:
                        st.caption(
                            (f"xG: {lhn} {live_stats['xg_h']:.2f}–{live_stats['xg_a']:.2f} {lan}  |  " if "xg_h" in _have else "")+
                            (f"Teh.Atak: {int(live_stats['dangerous_h'])}–{int(live_stats['dangerous_a'])}  |  " if "dangerous_h" in _have else "")+
                            f"Bkl.Ek Gol: {lp['expected_remaining']}  |  "
                            f"2.5 Üst: %{lp.get('o25',0)}"
                        )
                    with cb:
                        if st.button("🤖 Analiz", key=f"live_btn_{lid}", type="primary", use_container_width=True):
                            with st.spinner("🦙 Analiz ediliyor..."):
                                prompt = build_live_prompt(lhn, lan, minute_int, lhsc, lasc, ht_h, ht_a,
                                                           live_stats, lp, ld["hf"], ld["af"], ld["h2h"], league_code=_live_code(lm))
                                st.session_state["live_analyses"][lid] = groq_call(prompt)
                            st.rerun()

    if live_auto:
        time.sleep(58)
        st.rerun()

    st.stop()

def walk_forward_backtest(raw_df, min_team_history=4, max_team_history=25, edge_threshold_pp=3.0):
    """Chronological walk-forward evaluation for football-data.co.uk-style match CSVs.

    Each fixture uses only data from strictly earlier dates. Besides FT 1X2 and exact-score
    metrics, halftime columns enable HT/FT joint-probability and requested surprise-event
    evaluation. This is an honest baseline audit, not a guarantee of betting profit.
    """
    if raw_df is None or getattr(raw_df, "empty", True):
        return {"error": "CSV boş."}
    df = raw_df.copy()
    df.columns = [str(c).strip().replace("\ufeff", "") for c in df.columns]
    lookup = {c.lower().replace(" ", "").replace("_", ""): c for c in df.columns}

    def col(*names):
        for name in names:
            key = name.lower().replace(" ", "").replace("_", "")
            if key in lookup:
                return lookup[key]
        return None

    c_date = col("Date", "MatchDate")
    c_home = col("HomeTeam", "Home Team", "home")
    c_away = col("AwayTeam", "Away Team", "away")
    c_hg = col("FTHG", "FullTimeHomeGoals", "HomeGoals")
    c_ag = col("FTAG", "FullTimeAwayGoals", "AwayGoals")
    c_hthg = col("HTHG", "HalfTimeHomeGoals", "HomeHalfTimeGoals")
    c_htag = col("HTAG", "HalfTimeAwayGoals", "AwayHalfTimeGoals")
    c_odds = {"1": col("B365H", "PSH", "AvgH", "HomeOdds"),
              "X": col("B365D", "PSD", "AvgD", "DrawOdds"),
              "2": col("B365A", "PSA", "AvgA", "AwayOdds")}
    if not all((c_date, c_home, c_away, c_hg, c_ag)):
        return {"error": "CSV için Date, HomeTeam, AwayTeam, FTHG ve FTAG sütunları gerekiyor. ROI testi için B365H/B365D/B365A veya eşdeğer oran sütunları kullanılır."}

    df["__date"] = pd.to_datetime(df[c_date], dayfirst=True, errors="coerce", utc=True)
    df["__hg"] = pd.to_numeric(df[c_hg], errors="coerce")
    df["__ag"] = pd.to_numeric(df[c_ag], errors="coerce")
    df["__home"] = df[c_home].astype(str).str.strip()
    df["__away"] = df[c_away].astype(str).str.strip()
    if c_hthg:
        df["__hthg"] = pd.to_numeric(df[c_hthg], errors="coerce")
    else:
        df["__hthg"] = float("nan")
    if c_htag:
        df["__htag"] = pd.to_numeric(df[c_htag], errors="coerce")
    else:
        df["__htag"] = float("nan")
    has_ht_cols = bool(c_hthg and c_htag)
    df = df.dropna(subset=["__date", "__hg", "__ag"])
    df = df[(df["__home"] != "") & (df["__away"] != "") &
            (df["__home"] != "nan") & (df["__away"] != "nan")]
    df = df.sort_values("__date", kind="stable").reset_index(drop=True)
    if len(df) < 30:
        return {"error": f"Walk-forward test için çok az maç var ({len(df)}). En az 30, tercihen birkaç sezon veri yükleyin."}

    def _smoothed_mean(rows, column, prior, prior_n=5.0):
        vals = pd.to_numeric(rows[column], errors="coerce").dropna().tail(max_team_history)
        denom = len(vals) + prior_n
        return (float(vals.sum()) + float(prior) * prior_n) / denom if denom else float(prior)

    predictions, brier_vals, logloss_vals, exact_hits, scores = [], [], [], [], []
    combo_brier_vals, combo_logloss_vals = [], []
    special_events = {
        "İY/MS 1/2": {"pred": [], "actual": []},
        "İY/MS 2/1": {"pred": [], "actual": []},
        "İY 2-1": {"pred": [], "actual": []},
        "İY 1-2": {"pred": [], "actual": []},
        "İY 2-2": {"pred": [], "actual": []},
        "MS 3-3": {"pred": [], "actual": []},
    }
    roi_stakes, roi_returns, wins = 0, 0.0, 0
    htft_rows = 0
    for _, row in df.iterrows():
        # Same-date fixtures are excluded too, so no result from the test date can leak.
        hist = df[df["__date"] < row["__date"]]
        if hist.empty:
            continue
        home, away = row["__home"], row["__away"]
        league_home = float(hist["__hg"].mean())
        league_away = float(hist["__ag"].mean())
        if not math.isfinite(league_home) or not math.isfinite(league_away) or min(league_home, league_away) <= 0:
            continue
        hhome = hist[hist["__home"] == home].tail(max_team_history)
        aaway = hist[hist["__away"] == away].tail(max_team_history)
        if len(hhome) < min_team_history or len(aaway) < min_team_history:
            continue

        prior_n = 5.0
        h_att = _smoothed_mean(hhome, "__hg", league_home, prior_n) / league_home
        h_def = _smoothed_mean(hhome, "__ag", league_away, prior_n) / league_away
        a_att = _smoothed_mean(aaway, "__ag", league_away, prior_n) / league_away
        a_def = _smoothed_mean(aaway, "__hg", league_home, prior_n) / league_home
        lam_h = max(0.05, min(4.5, league_home * h_att * a_def))
        lam_a = max(0.05, min(4.5, league_away * a_att * h_def))

        joint_model = None
        actual_ht_available = (has_ht_cols and pd.notna(row.get("__hthg")) and pd.notna(row.get("__htag")))
        if has_ht_cols:
            hist_ht = hist.dropna(subset=["__hthg", "__htag"])
            if len(hist_ht) >= 30:
                league_ht_home = float(hist_ht["__hthg"].mean())
                league_ht_away = float(hist_ht["__htag"].mean())
                hhome_ht = hist_ht[hist_ht["__home"] == home].tail(max_team_history)
                aaway_ht = hist_ht[hist_ht["__away"] == away].tail(max_team_history)
                if (len(hhome_ht) >= min_team_history and len(aaway_ht) >= min_team_history
                        and league_ht_home > 0 and league_ht_away > 0):
                    h_ht_att = _smoothed_mean(hhome_ht, "__hthg", league_ht_home, prior_n) / league_ht_home
                    h_ht_def = _smoothed_mean(hhome_ht, "__htag", league_ht_away, prior_n) / league_ht_away
                    a_ht_att = _smoothed_mean(aaway_ht, "__htag", league_ht_away, prior_n) / league_ht_away
                    a_ht_def = _smoothed_mean(aaway_ht, "__hthg", league_ht_home, prior_n) / league_ht_home
                    lam_ht_h = max(0.01, min(lam_h * 0.65, league_ht_home * h_ht_att * a_ht_def))
                    lam_ht_a = max(0.01, min(lam_a * 0.65, league_ht_away * a_ht_att * h_ht_def))
                    joint_model = compute_joint_score_model(lam_h, lam_a, lam_ht_h, lam_ht_a)

        if joint_model:
            score_probs = joint_model["ms_mat"]
        else:
            score_probs = score_mat(lam_h, lam_a)
        total_prob = sum(score_probs.values())
        if total_prob <= 0:
            continue
        probs = {"1": sum(p for (gh, ga), p in score_probs.items() if gh > ga) / total_prob,
                 "X": sum(p for (gh, ga), p in score_probs.items() if gh == ga) / total_prob,
                 "2": sum(p for (gh, ga), p in score_probs.items() if gh < ga) / total_prob}
        outcome = "1" if int(row["__hg"]) > int(row["__ag"]) else "X" if int(row["__hg"]) == int(row["__ag"]) else "2"
        # `probs` are fractions (0..1), not percentage points.
        brier_vals.append(sum((probs[k] - (1.0 if k == outcome else 0.0)) ** 2 for k in ("1", "X", "2")))
        logloss_vals.append(-math.log(max(1e-12, probs[outcome])))
        top_score = max(score_probs, key=lambda t: score_probs[t])
        actual_score = (int(row["__hg"]), int(row["__ag"]))
        exact_hits.append(1 if top_score == actual_score else 0)

        row_result = {
            "Date": row["__date"].strftime("%Y-%m-%d"), "Home": home, "Away": away,
            "Actual": f"{actual_score[0]}-{actual_score[1]}",
            "Top score": f"{top_score[0]}-{top_score[1]}",
            "Model 1 %": round(probs["1"] * 100.0, 2), "Model X %": round(probs["X"] * 100.0, 2),
            "Model 2 %": round(probs["2"] * 100.0, 2), "Outcome": outcome,
        }
        if joint_model and actual_ht_available:
            ht_h, ht_a = int(row["__hthg"]), int(row["__htag"])
            ht_result = "1" if ht_h > ht_a else "X" if ht_h == ht_a else "2"
            actual_combo = f"{ht_result}/{outcome}"
            combo_probs = dict(joint_model["combos"])
            combo_brier_vals.append(sum((combo_probs.get(k, 0.0) / 100.0 - (1.0 if k == actual_combo else 0.0)) ** 2
                                        for k in ("1/1", "1/X", "1/2", "X/1", "X/X", "X/2", "2/1", "2/X", "2/2")))
            combo_logloss_vals.append(-math.log(max(1e-12, combo_probs.get(actual_combo, 0.0) / 100.0)))
            htft_rows += 1
            special_probs = {
                "İY/MS 1/2": combo_probs.get("1/2", 0.0) / 100.0,
                "İY/MS 2/1": combo_probs.get("2/1", 0.0) / 100.0,
                "İY 2-1": joint_model["ht_mat"].get((2, 1), 0.0) / 100.0,
                "İY 1-2": joint_model["ht_mat"].get((1, 2), 0.0) / 100.0,
                "İY 2-2": joint_model["ht_mat"].get((2, 2), 0.0) / 100.0,
                "MS 3-3": joint_model["ms_mat"].get((3, 3), 0.0) / 100.0,
            }
            actuals = {
                "İY/MS 1/2": actual_combo == "1/2",
                "İY/MS 2/1": actual_combo == "2/1",
                "İY 2-1": (ht_h, ht_a) == (2, 1),
                "İY 1-2": (ht_h, ht_a) == (1, 2),
                "İY 2-2": (ht_h, ht_a) == (2, 2),
                "MS 3-3": actual_score == (3, 3),
            }
            for event_name, event_p in special_probs.items():
                special_events[event_name]["pred"].append(event_p)
                special_events[event_name]["actual"].append(1 if actuals[event_name] else 0)
            row_result.update({
                "Actual HT": f"{ht_h}-{ht_a}",
                "Model İY/MS 1/2 %": round(special_probs["İY/MS 1/2"] * 100.0, 3),
                "Model İY/MS 2/1 %": round(special_probs["İY/MS 2/1"] * 100.0, 3),
                "Model İY 2-1 %": round(special_probs["İY 2-1"] * 100.0, 3),
                "Model İY 1-2 %": round(special_probs["İY 1-2"] * 100.0, 3),
                "Model İY 2-2 %": round(special_probs["İY 2-2"] * 100.0, 3),
                "Model MS 3-3 %": round(special_probs["MS 3-3"] * 100.0, 3),
                "Actual İY/MS": actual_combo,
            })
        scores.append(row_result)

        prices = {}
        for result, column in c_odds.items():
            if column:
                val = pd.to_numeric(pd.Series([row.get(column)]), errors="coerce").iloc[0]
                if pd.notna(val) and float(val) > 1.0:
                    prices[result] = float(val)
        if len(prices) == 3:
            inv = {k: 1.0 / v for k, v in prices.items()}
            denom = sum(inv.values())
            market = {k: v / denom for k, v in inv.items()}
            edge_candidates = [(probs[k] - market[k], k) for k in probs]
            edge, selection = max(edge_candidates)
            if edge * 100 >= edge_threshold_pp:
                roi_stakes += 1
                won = selection == outcome
                wins += int(won)
                roi_returns += prices[selection] if won else 0.0

    n = len(brier_vals)
    if n == 0:
        return {"error": "Veri var ancak takımlar için yeterli geçmiş maç bulunamadı. Daha uzun tarih aralığı yükleyin."}
    event_metrics = {}
    for event_name, values in special_events.items():
        if values["pred"]:
            pred = values["pred"]
            actual = values["actual"]
            event_metrics[event_name] = {
                "tested": len(pred),
                "mean_predicted_pct": round(sum(pred) / len(pred) * 100.0, 3),
                "actual_rate_pct": round(sum(actual) / len(actual) * 100.0, 3),
                "brier": round(sum((p - y) ** 2 for p, y in zip(pred, actual)) / len(pred), 6),
            }
    return {
        "matches_tested": n,
        "brier_1x2": round(sum(brier_vals) / n, 4),
        "log_loss_1x2": round(sum(logloss_vals) / n, 4),
        "top_exact_score_hit_pct": round(sum(exact_hits) / n * 100.0, 2),
        "htft_tested": htft_rows,
        "htft_brier": round(sum(combo_brier_vals) / len(combo_brier_vals), 4) if combo_brier_vals else None,
        "htft_log_loss": round(sum(combo_logloss_vals) / len(combo_logloss_vals), 4) if combo_logloss_vals else None,
        "special_event_metrics": event_metrics,
        "bets": roi_stakes,
        "roi_pct": round((roi_returns - roi_stakes) / roi_stakes * 100, 2) if roi_stakes else None,
        "bet_hit_pct": round(wins / roi_stakes * 100, 2) if roi_stakes else None,
        "edge_threshold_pp": edge_threshold_pp,
        "rows": scores,
        "warning": "Bu, CSV üzerindeki kronolojik walk-forward temel Poisson testidir. İY/MS metrikleri yalnızca yeterli geçmiş İY verisi mevcut maçlarda hesaplanır. Sonuçlar gelecekteki kârı garanti etmez.",
    }

def _render_walk_forward_result(bt_result, title="Walk-forward test"):
    if not isinstance(bt_result, dict):
        st.error("Backtest sonucu okunamadı.")
        return
    if bt_result.get("error"):
        st.error(bt_result["error"])
        return
    st.markdown(f"**{title}**")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Test edilen maç", f"{bt_result['matches_tested']:,}")
    m2.metric("1X2 Brier (düşük iyi)", bt_result["brier_1x2"])
    m3.metric("1X2 Log loss (düşük iyi)", bt_result["log_loss_1x2"])
    m4.metric("Kesin skor top-1 isabet", f"%{bt_result['top_exact_score_hit_pct']}")
    if bt_result.get("htft_tested", 0):
        h1, h2, h3 = st.columns(3)
        h1.metric("İY/MS test edilen", f"{bt_result['htft_tested']:,}")
        h2.metric("İY/MS Brier (düşük iyi)", bt_result.get("htft_brier") if bt_result.get("htft_brier") is not None else "—")
        h3.metric("İY/MS Log loss (düşük iyi)", bt_result.get("htft_log_loss") if bt_result.get("htft_log_loss") is not None else "—")
        event_metrics = bt_result.get("special_event_metrics", {}) or {}
        if event_metrics:
            evt_rows = []
            for name, metric in event_metrics.items():
                evt_rows.append({
                    "Senaryo": name,
                    "Test örneği": metric.get("tested", 0),
                    "Ortalama model olasılığı %": metric.get("mean_predicted_pct"),
                    "Gerçekleşme oranı %": metric.get("actual_rate_pct"),
                    "Brier (düşük iyi)": metric.get("brier"),
                })
            st.markdown("**Sürpriz/dönüş olasılığı kalibrasyonu**")
            st.dataframe(pd.DataFrame(evt_rows), use_container_width=True, hide_index=True)
    if bt_result.get("bets"):
        r1, r2, r3 = st.columns(3)
        r1.metric("Edge eşiğini geçen bahis", bt_result["bets"])
        r2.metric("Geçmiş ROI", f"%{bt_result['roi_pct']}")
        r3.metric("Bahis isabeti", f"%{bt_result['bet_hit_pct']}")
    else:
        st.info("Belirlenen edge eşiğini geçen ve geçerli oranı bulunan bahis çıkmadı.")
    st.dataframe(pd.DataFrame(bt_result["rows"]), use_container_width=True, hide_index=True)
    st.warning(bt_result["warning"])


# ══════════════════════════════════════════════════════════════════
# GEÇMİŞ VERİDE WALK-FORWARD BACKTEST
# ══════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════
# KONTROLLER
# ══════════════════════════════════════════════════════════════════
fetch_btn = _slot_btn.button("🔍 Maçları Çek", type="primary", use_container_width=True)
_auto_open = st.sidebar.toggle("Açılışta bugünün maçlarını çek", value=bool(store()["prefs"].get("auto_open")), key="auto_open",
                               help="Açıkken uygulama açılır açılmaz maçlar çekilir ve fırsatlar listelenir.")
if _auto_open != bool(store()["prefs"].get("auto_open")):
    store()["prefs"]["auto_open"] = _auto_open
    store_save()
if _auto_open and not st.session_state.get("_auto_done") and not st.session_state.matches:
    fetch_btn = True
st.session_state["_auto_done"] = True
retry_btn = st.sidebar.button("🧹 Önbelleği temizle ve yeniden çek", use_container_width=True,
                              help="Sonuçlar eksik veya eski görünüyorsa kullan.")
if retry_btn:
    for _fn in (highlightly_fixtures, ninjas_fixtures, _espn_scoreboard, _openliga_season):
        try:
            _fn.clear()
        except Exception:
            pass
    fetch_btn = True

# ══════════════════════════════════════════════════════════════════
# MAÇLARI ÇEK
# ══════════════════════════════════════════════════════════════════
if fetch_btn:
    with st.spinner("Maçlar çekiliyor..."):
        matches, _match_source, _match_hint, _sofa_meta = get_matches_for_selection(
            AF_KEY_DEFAULT, sel_all_leagues, sel_af_id, sel_season_year,
            sel_code, sel_date.strftime("%Y-%m-%d"), max_match, league_index,
            league_name=sel_label, country_name=(sel_league_obj["country"] if sel_league_obj else None),
            highlightly_id=(sel_highlightly_id if not sel_all_leagues else None),
            ninjas_code=(sel_ninjas_code if not sel_all_leagues else None)
        )
    if "Highlightly" in _match_source and "API-Football" not in _match_source:
        _source = "highlightly"
    elif "API Ninjas" in _match_source:
        _source = "api_ninjas"
    elif "API-Football" in _match_source:
        _source = "af"
    elif _match_source.startswith("Sofascore"):
        _source = "sofa"
    elif _match_source.startswith("football-data.org"):
        _source = "fdorg"
    elif "ESPN" in _match_source:
        _source = "espn"
    elif "OpenLigaDB" in _match_source:
        _source = "openliga"
    else:
        _source = "none"
    st.session_state["match_source"] = _match_source
    if not matches:
        st.error(f"**{sel_date:%d.%m.%Y} · {sel_label or 'TÜM LİGLER'}** için maç verisi alınamadı. (Denenen kaynak: {_match_source})")
        if _match_hint:
            st.warning(_match_hint)
        st.info("Bu mesaj tek başına o gün maç olmadığı anlamına gelmez. Sağlayıcı hata/plan bilgilerini yukarıdaki tanı bölümünden kontrol et.")
        st.stop()
    st.session_state["_hist_failed"] = set()  # önceki denemede alınamayan geçmişi yeniden dene
    st.session_state.matches=matches
    st.session_state.mdata={}
    st.session_state.analyses={}
    with st.spinner("📊 Lig verileri..."):
        standings = get_standings_dispatch(
            AF_KEY_DEFAULT, _source, sel_af_id, sel_season_year, sel_code, _sofa_meta,
            highlightly_id=sel_highlightly_id, ninjas_code=sel_ninjas_code
        )
        scorers = get_scorers_dispatch(AF_KEY_DEFAULT, _source, sel_af_id, sel_season_year, sel_code, _sofa_meta)
        time.sleep(0.3)
    with st.spinner("Model geçmiş maçlarla sınanıyor (günde bir kez, 1 dakika kadar sürebilir)..."):
        try:
            _engine = train_engine(str(date.today()))
        except Exception as exc:
            _engine = None
            _record_provider_diagnostic("Model sınavı", type(exc).__name__, str(exc)[:120])
    st.session_state["_engine"] = _engine
    _contexts = {}
    bar=st.progress(0)
    for i,m in enumerate(matches):
        mid=m["id"]
        hid=m["homeTeam"]["id"]
        aid=m["awayTeam"]["id"]
        hn=m["homeTeam"]["name"]
        an=m["awayTeam"]["name"]
        bar.progress(i/len(matches),text=f"({i+1}/{len(matches)}) {hn} – {an}")
        _match_data_source = m.get("_source") or _source
        _key = m.get("_curated_key") or (sel_league_obj or {}).get("curated_key")
        _lg_row = next((x for x in league_index if x.get("curated_key") == _key), {})
        _when = _match_datetime(m.get("utcDate"))
        _before = str(_when.date() if _when else sel_date)
        (h_rows, a_rows), _h2h_rows, _averages = collect_match_history(
            _key, _lg_row.get("highlightly_id"), m, _match_data_source, _before, n_form, n_h2h)
        _forms = []
        for _rows, _tid, _espn_id in zip((h_rows, a_rows), (hid, aid), m.get("_espn_ids") or (None, None)):
            if len(_rows) < 5 and _espn_id:
                _rows = max(_rows, espn_team_rows(_espn_id, _tid, _before, n_form), key=_row_quality)
            if len(_rows) < 5 or not _ht_count(_rows):
                _rows = max(_rows, get_team_matches_dispatch(AF_KEY_DEFAULT, _tid, n_form, _match_data_source) or [],
                            key=_row_quality)
            _forms.append(parse_form(_rows, _tid))
        hf, af = _forms
        if not _h2h_rows:
            _h2h_rows = get_h2h_dispatch(AF_KEY_DEFAULT, _match_data_source, hid, aid, mid, n_h2h)
        h2h = parse_h2h(_h2h_rows, hid)
        # Madde: "asla sahte kesinlik üretme" — form verisi gerçekten boşsa
        # (API limiti/hata) bunu sessizce 1.2 varsayılan xG'ye gömüp her
        # maçı aynı gösterme; açıkça işaretle ki kullanıcı fark etsin.
        _form_partial = min(hf.get("n", 0), af.get("n", 0)) < 3  # lig ortalamasıyla tamamlanır, kupona girmez
        _form_missing = False
        _same_src = _match_data_source == _source  # başka kaynağın takım ID'siyle tablo okunmaz
        h_s=find_standing(standings,hid) if _same_src else {}
        a_s=find_standing(standings,aid) if _same_src else {}
        h_sc=find_scorer(scorers,hid) if _same_src else {}
        a_sc=find_scorer(scorers,aid) if _same_src else {}
        oa = None
        matched_odds = None
        special_odds = None
        btts_odds = None
        score_model = None
        _match_league_name = (m.get("_curated_league_name") or m.get("_hl_league_name")
                              or m.get("_af_league_name") or sel_label)
        _match_country = (m.get("_curated_country") or m.get("_hl_country")
                          or m.get("_af_country") or (sel_league_obj["country"] if sel_league_obj else ""))
        _m_code = sel_code or _CURATED_FD_CODES.get(_key)
        if auto_odds:
            _match_date = m.get("utcDate","")[:10]
            matched_odds = get_match_odds(
                _m_code, odds_api_key, hn, an, auto_odds,
                match_date=_match_date,
                af_key=apifootball_key,
                league_name=_match_league_name,
                country_name=_match_country,
                couk_code=_CSV_HT.get(_key),
            )
        if not matched_odds:  # anahtarsız gerçek oran
            matched_odds = odds_from_espn(m.get("_espn_odds"))
        _market_xg = xg_from_odds(matched_odds)
        _odds_xg = _market_xg if _form_partial else None
        if (_key, _before) not in _contexts:
            _contexts[_key, _before] = league_context(_key, _lg_row.get("highlightly_id"), _before)
        _ctx = _contexts[_key, _before]
        _nh, _na = match_team_name(hn, _ctx["names"]), match_team_name(an, _ctx["names"])
        _rated = rating_xg(_ctx["ratings"], _nh, _na)
        if _rated and (_engine or {}).get("elo") and _nh in _ctx["elo"] and _na in _ctx["elo"]:
            _eb = elo_blend(*(np.array([v]) for v in (*_rated, _ctx["elo"][_nh] - _ctx["elo"][_na])), _engine["elo"])
            _rated = float(_eb[0][0]), float(_eb[1][0])
        _teams = (_ctx["ratings"] or {}).get("teams", {})
        _adjust = engine_adjust(_engine, _ctx, _nh, _na)
        _info = {"adjust": _adjust, "mxg": _market_xg, "rating": (_teams.get(_nh), _teams.get(_na)), "table": (table_note(_ctx, _nh), table_note(_ctx, _na)),
                 "last": ([x.get("utcDate") for x in h_rows[:5]], [x.get("utcDate") for x in a_rows[:5]]),
                 "char": (_ctx["back"].factor(_nh, _na), _ctx["back"].factor(_na, _nh)) if _nh and _na and _ctx["back"].n >= 50 else None}
        if _form_missing:
            # No generic xG defaults: do not produce a synthetic score model.
            hxg = axg = h_htxg = a_htxg = None
            ms_mat = ht_mat = {}
            stats = {"model_available": False, "coverage_pct": 0.0}
            top_ms = top_ht = []
        else:
            hxg = calc_xg(hf, af, True)
            axg = calc_xg(af, hf, False)
            if _form_partial or None in (hxg, axg):
                _form_partial = True
                hxg, axg = _odds_xg or (fallback_xg(hf, af, _averages, True), fallback_xg(af, hf, _averages, False))
            else:
                _E = _engine or {"w": 0.0, "keep": 0.15}  # sınav yapılamadıysa piyasaya ağırlık ver
                if _rated and _E["w"]:  # rakip gücüyle harmanla
                    hxg, axg = (x * (1 - _E["w"]) + y * _E["w"] for x, y in zip((hxg, axg), _rated))
                _info["own"] = float(hxg), float(axg)
                if _market_xg:
                    _own, _mkt = (batch_model(*(np.array([v]) for v in (x, y, x * HT_GOAL_SHARE, y * HT_GOAL_SHARE)))
                                  for x, y in ((hxg, axg), _market_xg))
                    _info["gap"] = max(abs(sum(_own[f"{a}/{r}"][0] - _mkt[f"{a}/{r}"][0] for a in "1X2")) for r in "1X2") * 100
                    hxg, axg = (x * _E["keep"] + y * (1 - _E["keep"]) for x, y in zip((hxg, axg), _market_xg))
                hxg, axg = round(float(hxg), 3), round(float(axg), 3)
            h_htxg = calc_ht_xg(hf, af, hxg)
            a_htxg = calc_ht_xg(af, hf, axg)
            if h_htxg is None: h_htxg = round(hxg * HT_GOAL_SHARE, 3)
            if a_htxg is None: a_htxg = round(axg * HT_GOAL_SHARE, 3)
            if None in (hxg, axg, h_htxg, a_htxg):
                _form_missing = True
                hxg = axg = h_htxg = a_htxg = None
                ms_mat = ht_mat = {}
                stats = {"model_available": False, "coverage_pct": 0.0}
                top_ms = top_ht = []
            else:
                # First-half xG is capped consistently inside the final-match goal budget.
                h_htxg = round(min(float(h_htxg), float(hxg) * 0.65), 3)
                a_htxg = round(min(float(a_htxg), float(axg) * 0.65), 3)
                score_model = compute_joint_score_model(hxg, axg, h_htxg, a_htxg, adjust=_adjust)
                if score_model:
                    h_htxg = score_model["ht_xg_home"]
                    a_htxg = score_model["ht_xg_away"]
                    ms_mat = score_model["ms_mat"]
                    ht_mat = score_model["ht_mat"]
                    stats = compute_stats(ms_mat, ht_mat, joint_model=score_model)
                    top_ms = sorted(ms_mat.items(), key=lambda x: -x[1])
                    top_ht = sorted(ht_mat.items(), key=lambda x: -x[1])
                else:
                    _form_missing = True
                    hxg = axg = h_htxg = a_htxg = None
                    ms_mat = ht_mat = {}
                    stats = {"model_available": False, "coverage_pct": 0.0}
                    top_ms = top_ht = []
        if auto_odds:
            # Additional HT/FT and correct-score markets are one-event calls and
            # are optional to control quota consumption.
            if (fetch_special_markets and odds_api_key and matched_odds
                    and matched_odds.get("event_id")):
                _special_sport = (FD_TO_ODDSAPI_SPORT.get(_m_code)
                                  or _oddsapi_sport_for_competition(_match_league_name, _match_country))
                special_odds = fetch_odds_api_special_markets(
                    odds_api_key, _special_sport, matched_odds.get("event_id")
                )
            # İY KG / MS KG gerçek oranları (mevcut sağlayıcılar; bulunamazsa None kalır).
            if fetch_special_markets and not _form_missing:
                try:
                    _btts_sport = (FD_TO_ODDSAPI_SPORT.get(_m_code)
                                   or _oddsapi_sport_for_competition(_match_league_name, _match_country))
                    btts_odds = get_btts_market_odds(
                        odds_api_key, _btts_sport, (matched_odds or {}).get("event_id"),
                        af_key=apifootball_key,
                        af_fixture_id=(mid if _match_data_source == "af" else None),
                    )
                except Exception:
                    btts_odds = None

        if matched_odds and not _form_missing:
            oa = analyze_odds(
                matched_odds["o1"], matched_odds["ox"], matched_odds["o2"],
                stats, hn, an, market_consensus=matched_odds.get("consensus_probs")
            )
            if matched_odds.get("best_price_books"):
                oa["best_price_books"] = matched_odds["best_price_books"]
            if matched_odds.get("bookmaker_count") is not None:
                oa["bookmaker_count"] = matched_odds["bookmaker_count"]
            if matched_odds.get("o25_ov"):
                oa["o25_ov"] = matched_odds["o25_ov"]
                oa["o25_un"] = matched_odds.get("o25_un")
            oa["_source"] = matched_odds.get("source","?")
        elif use_manual_odds and manual_o1 and not _form_missing:
            oa = analyze_odds(manual_o1, manual_ox, manual_o2, stats, hn, an)
            oa["_source"] = "manuel"
        elif not _form_missing:
            est = None if len(matches) > 25 else estimate_odds_with_groq(hn, an, stats, hf, af, h2h, h_s, a_s)
            if est:
                oa = analyze_odds(est["o1"], est["ox"], est["o2"], stats, hn, an)
                oa["_source"] = est["source"]

        pattern_data = None
        _couk = _CSV_HT.get(_key) or FD_ORG_TO_COUK.get(_m_code)
        if _couk and oa and not _form_missing and odds_provenance(oa.get("_source", "")).get("is_real", False):
            o1_v = oa["o1"]
            ox_v = oa["ox"]
            o2_v = oa["o2"]
            pattern_data, total_rows = auto_pattern_search(
                _couk, o1_v, ox_v, o2_v,
                n_seasons=n_seasons, tol=tolerance
            )

        prompt = (build_prompt(hn,an,hf,af,h2h,hxg,axg,h_htxg,a_htxg,
                               stats,h_s,a_s,h_sc,a_sc,top_ms,top_ht,
                               odds_analysis=oa)
                  if not _form_missing else "")

        _m_league_name = _match_league_name
        _m_country     = _match_country
        _m_season      = m.get("_af_season") or sel_season_year or (
            lambda d: d.year if d.month >= 7 or _key in ("no_eliteserien", "no_1div", "se_allsvenskan", "se_superettan", "jp_j1", "jp_j2",
                                                          "kr_kleague1", "kr_k2", "cn_superleague") else d.year - 1)(_when or sel_date)
        _m_dq = (sel_league_obj["data_quality"] if sel_league_obj else
                 next((l["data_quality"] for l in league_index
                       if l["league_id"] == m.get("_af_league_id")), None))

        st.session_state.mdata[mid]={
            "match":m,"prompt":prompt,"hf":hf,"af":af,"h2h":h2h,
            "hxg":hxg,"axg":axg,"h_htxg":h_htxg,"a_htxg":a_htxg,
            "stats":stats,"top_ms":top_ms,"top_ht":top_ht,
            "score_model":score_model,
            "h_stand":h_s,"a_stand":a_s,"h_sc":h_sc,"a_sc":a_sc,
            "odds_analysis":oa,
            "raw_odds":matched_odds,
            "special_odds":special_odds,
            "btts_odds":btts_odds,
            "pattern_data":pattern_data,
            "league_name": _m_league_name,
            "league_country": _m_country,
            "league_season": _m_season,
            "data_quality": _m_dq,
            "form_missing": _form_missing,
            "curated_key": _key,
            "form_partial": _form_partial,
            "engine": _info,
            "recent": tuple([_recent_row(x, t) for x in r[:10] if (x.get("score", {}).get("fullTime") or {}).get("home") is not None]
                            for r, t in ((h_rows, hid), (a_rows, aid))),
            "veri": ("YOK" if _form_missing else
                     ("🟠 Gerçek orandan" if _odds_xg else "🟠 Tek takım formu" if (hf or af) else
                      "🔴 Lig ortalaması" if _averages else "🔴 Genel ortalama") if _form_partial else
                     "Gerçek İY" if min(hf.get("ht_n", 0), af.get("ht_n", 0)) >= 5 else "İY tahmini (%44)"),
        }
    bar.progress(1.0)
    time.sleep(0.3)
    bar.empty()
    st.session_state["_last_diagnostics"] = list(_PROVIDER_DIAGNOSTICS)
    st.session_state["_fetched_at"] = time.time()
    st.session_state["_ledger_pending"] = st.session_state["_deep_pending"] = True
    st.session_state["_fetched_scope"] = (str(sel_date), sel_label)

# ══════════════════════════════════════════════════════════════════
# TOPLU ANALİZ
# ══════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════
# MAÇ TARAMA — İY Skor & Dönüş Olasılıkları (madde: kullanıcı isteği)
# Groq analiz beklemez — 'Maçları Çek' anında hesaplanmış Poisson/istatistik
# verisinden anında üretilir. İY 2-1/1-2/2-2 gibi yüksek-varyans skorları
# ve İY/MS dönüş (2/1, 1/2) potansiyeli yüksek maçları öne çıkarır; BANKO
# (kural bazlı yüksek güven) ve NORMAL seçenekleri ayrı gösterir.
# ══════════════════════════════════════════════════════════════════
def _ht_score_pct(top_ht, hg, ag):
    for (h2, a2), v in top_ht:
        if h2 == hg and a2 == ag:
            return round(v, 1)
    return 0.0


def classify_scan_bucket(model_available, has_banko, surprise_score, threshold=5.0):
    """Classify scan rows without marking every match as a surprise just
    because the model can calculate at least one long-shot scenario."""
    if not model_available:
        return "⚪ VERİ YETERSİZ"
    if has_banko:
        return "🟢 BANKO"
    try:
        peak = float(surprise_score or 0.0)
    except (TypeError, ValueError):
        peak = 0.0
    return "💣 SÜRPRİZ" if peak >= float(threshold) else "🟡 NORMAL"


# ══════════════════════════════════════════════════════════════════
# OTOMATİK KUPONLAR — Sürpriz Sistem, Banko ve 6+ Gol
# ══════════════════════════════════════════════════════════════════
SURPRISE_MIN_PCT = 4.0      # Sürpriz seçimin kupona girmesi için en düşük olasılık
SURPRISE_MAX_MATCHES = 12   # Sürpriz sistem kuponundaki en fazla maç sayısı
_SURPRISE_TYPES = {
    "İY skorları (2-1, 1-2, 2-2)": "İY",
    "İY/MS dönüş (1/2, 2/1)": "İY/MS",
    "Yüksek gollü MS skorları (4+ gol)": "MS",
}


def _coupon_is_upcoming(match):
    """Maç henüz başlamamışsa True döner."""
    import datetime as _dt
    if match.get("status") in ("FINISHED", "IN_PLAY", "PAUSED", "CANCELLED",
                               "SUSPENDED", "POSTPONED"):
        return False
    try:
        start = _dt.datetime.fromisoformat(str(match.get("utcDate", "")).replace("Z", "+00:00"))
    except ValueError:
        return True  # Saat bilgisi okunamazsa durum alanına güven
    if start.tzinfo is None:
        start = start.replace(tzinfo=_dt.timezone.utc)
    return start > _dt.datetime.now(_dt.timezone.utc)


def _coupon_pool(mdata, only_upcoming=True, include_partial=False):
    """Kupona girebilecek (gerçek form verisiyle modellenmiş) maçlar."""
    pool = []
    for d in mdata.values():
        match = d.get("match", {})
        if d.get("form_missing") or not d.get("stats", {}).get("model_available", False):
            continue
        if d.get("form_partial") and not include_partial:
            continue
        if only_upcoming and not _coupon_is_upcoming(match):
            continue
        home = match["homeTeam"]["name"]
        away = match["awayTeam"]["name"]
        pool.append((f"{home} — {away}", home, away, d))
    return pool


_SURPRISE_GROUPS = {
    "⏱️ İlk yarı skoru": ("İY 2-1", "İY 1-2", "İY 2-2"),
    "🔄 İY/MS dönüş": ("İY/MS 2/1", "İY/MS 1/2"),
    "🎯 Maç skoru": ("MS",),
}


_COMMON_SCORES = {(0, 0), (1, 0), (0, 1), (1, 1), (2, 1), (1, 2)}


def standout_score(top_ms, min_pct=5.0, skip=()):
    """Maça özgü skor: ortalama bir maça (1,45-1,15 gol) göre belirgin biçimde öne çıkan skor;
    hem artış hem olasılığın kendisi sayılır, böylece 5-0 gibi uç skorlara kaymaz.
    En olası skor neredeyse her maçta 1-1, 1-0 veya 2-1 çıktığı için maçları ayırt etmez."""
    rows = [(float(p), h, a) for (h, a), p in top_ms or [] if (h, a) not in skip]
    good = [r for r in rows if r[0] >= min_pct] or sorted(rows, reverse=True)[:1]
    if not good:
        return None
    pct, h, a = max(good, key=lambda r: r[0] * math.log(max(r[0], 1e-9) / max(poi(1.45, r[1]) * poi(1.15, r[2]) * 100.0, 1e-6)))
    return h, a, pct


def rank_surprises(pool, high_scoring=False):
    """Her sürpriz türü için maçları modelin olasılığına göre kendi içinde sıralar.
    Maç skorunda sıradan skorlar (0-0, 1-0, 0-1, 1-1, 2-1, 1-2) dışındaki, maça özgü skor alınır."""
    out = {code: [] for codes in _SURPRISE_GROUPS.values() for code in codes}
    for name, _home, _away, d in pool:
        combos = dict(d.get("stats", {}).get("combos", []))
        for h, a in ((2, 1), (1, 2), (2, 2)):
            out[f"İY {h}-{a}"].append((score_probability(d.get("top_ht", []), h, a), name, f"İY {h}-{a}"))
        for code in ("2/1", "1/2"):
            out[f"İY/MS {code}"].append((float(combos.get(code, 0) or 0), name, f"İY/MS {code}"))
        rows = [x for x in d.get("top_ms", []) if not high_scoring or sum(x[0]) >= 4]
        best = standout_score(rows, 3.0 if high_scoring else 5.0, _COMMON_SCORES)
        if best:
            out["MS"].append((best[2], name, f"MS {best[0]}-{best[1]}"))
    return {code: [{"match": n, "pick": k, "pct": p} for p, n, k in sorted(rows, key=lambda r: -r[0]) if p > 0]
            for code, rows in out.items()}


def build_surprise_coupon(ranked, per_type=1, max_matches=SURPRISE_MAX_MATCHES):
    """Her türün en yüksek olasılıklı maçını sırayla alır; bir maç kupona bir kez girer."""
    picks, used = [], set()
    for _ in range(per_type):
        for rows in ranked.values():
            best = next((r for r in rows if r["match"] not in used), None)
            if best and len(picks) < max_matches:
                used.add(best["match"])
                picks.append(best)
    return picks


def build_normal_coupon(pool, size, low=45.0, high=65.0, max_same=2):
    """Banko kadar güvenli olmayan, sürpriz kadar uzak olmayan seçimler."""
    # önce kontroller, sonra gerçek orana göre beklenen değer (oran yoksa tipik şirket payı varsayılır), sonra maça özgü üstünlük
    normal_key = lambda p: (_bet_score(p)[0], round(p["value"] if p["value"] is not None else -0.06, 2), p["edge"])
    best = []
    for item in pool:
        options = [p for p in match_bets(*item, [g for g in BET_GROUPS if g not in ("Çifte şans", "Oyuncu")])
                   if low <= p["pct"] < high and p["edge"] > 0]
        if options:
            best.append(sorted(options, key=normal_key, reverse=True)[:6])
    best.sort(key=lambda b: normal_key(b[0]), reverse=True)
    picks, count = [], {}
    for options in best:
        p = next((x for x in options if count.get(x["pick"], 0) < max_same), None)
        if p and len(picks) < size:
            count[p["pick"]] = count.get(p["pick"], 0) + 1
            picks.append(p)
    return picks


def build_six_plus_coupon(pool, size):
    """6+ gol olasılığı en yüksek maçlar."""
    picks = [{"match": name, "pick": "6+ Gol", "pct": float(d["stats"].get("u6", 0.0))}
             for name, _home, _away, d in pool]
    picks = [p for p in picks if p["pct"] > 0]
    picks.sort(key=lambda p: -p["pct"])
    return picks[:size]


def _hit_distribution(pcts):
    """dist[k] = tam k seçimin tutma olasılığı (maçlar bağımsız varsayılır)."""
    dist = [1.0]
    for pct in pcts:
        p = max(0.0, min(1.0, pct / 100.0))
        new = [0.0] * (len(dist) + 1)
        for k, value in enumerate(dist):
            new[k] += value * (1.0 - p)
            new[k + 1] += value * p
        dist = new
    return dist


def _coupon_table(picks):
    """Kuponu okunaklı kart olarak gösterir."""
    from html import escape
    info = {f"{d['match']['homeTeam']['name']} — {d['match']['awayTeam']['name']}": d
            for d in st.session_state.get("mdata", {}).values()}
    rows = []
    for i, p in enumerate(picks, 1):
        d = info.get(p["match"], {})
        side = [f"oran {p['odds']:.2f}"] if p.get("odds") else []
        if p.get("ev") is not None:
            side.append(f"değer %{p['ev']:+.0f}")
        elif p.get("value") is not None:
            side.append(f"EV %{p['value'] * 100:+.1f}")
        if p.get("strong"):
            side.append("🟢 banko")
        if ((d.get("engine") or {}).get("gap") or 0) >= 12:
            side.append("⚠️ piyasa farklı düşünüyor")
        marks = {True: "✅", False: "⚠️"}
        why = "".join(f'<div class="cp-meta">{escape(x)}</div>' for x in p.get("why") or [])
        if "checks" in p:
            c = p["checks"]
            why += '<div class="cp-meta">' + " · ".join(f"{n} {marks.get(c.get(k), '➖')}" for k, n in
                                                        (("form", "Form"), ("kadro", "Kadro"), ("piyasa", "Piyasa"), ("deger", "Fiyat"))) + "</div>"
        rows.append(
            f'<div class="cp-row"><div><div class="cp-match">{i}. {escape(p["match"])}</div>'
            f'<div class="cp-meta">{_when_text(d.get("match") or {})} · {escape(str(d.get("league_name", "")))}</div>'
            f'<div class="cp-pick">{escape(_iddaa_market(p["pick"]))}</div>{why}</div>'
            f'<div><div class="cp-pct">%{p["pct"]:.1f}</div><div class="cp-side">{" · ".join(side)}</div></div></div>')
    st.markdown('<div class="cp-card">' + "".join(rows) + "</div>", unsafe_allow_html=True)


def _coupon_text(title, picks):
    lines = [title] + [f"{i}. {p['match']} | {p['pick']} | %{p['pct']:.2f}"
                       for i, p in enumerate(picks, 1)]
    return "\n".join(lines)


def _combined_caption(picks):
    coupon_summary_box(picks)


# ── KG SÜRPRİZ KUPONU: İY KG VAR / MS KG VAR ayrı seçilebilir bahisler ──
_KG_COUPON_MARKETS = {
    "İY KG VAR / MS KG VAR": "kg_combo",
    "İY skorları (2-1, 1-2, 2-2)": "İY",
    "İY/MS dönüş (1/2, 2/1)": "İY/MS",
    "MS yüksek skor (3-3, 4+ gol)": "MS",
}
_KG_COUPON_MODES = ("Dengeli Sürpriz", "Agresif Yüksek Oran", "Değer Odaklı Sürpriz")
_KG_BALANCED_MIN_PCT = 8.0
_SCENARIO_ODDS_MARKET = {"İY": "correct_score_h1", "MS": "correct_score", "İY/MS": "halftime_fulltime"}


def _kg_coupon_candidates(d, selected):
    """Bir fikstür için kupona girebilecek seçenekler; oran yalnızca gerçek API verisinden gelir."""
    stats = d.get("stats", {})
    out = []
    btts_rows = {r["market"]: r for r in build_btts_market_rows(
        stats, d.get("btts_odds"), d.get("hf", {}), d.get("af", {}), d.get("h2h", {}), d.get("pattern_data"))}
    for label, code in (("İY KG VAR / MS KG VAR", "kg_combo"),):
        if code in selected and label in btts_rows:
            r = btts_rows[label]
            out.append({"pick": label, "pct": r["pct"], "odds": r["odds"], "market_pct": r["market_pct"],
                        "ev": r["ev"], "conf": f"{r['emoji']} {r['label']}"})
    periods = {c for c in selected if c in _SCENARIO_ODDS_MARKET}
    if periods:
        n_h = (d.get("hf") or {}).get("n", 0)
        n_a = (d.get("af") or {}).get("n", 0)
        form_ok = min(n_h, n_a) >= 5
        coverage_ok = float(stats.get("coverage_pct", 0) or 0) >= 99.0
        markets = ((d.get("special_odds") or {}).get("markets") or {})
        for c in build_surprise_scenarios(d.get("top_ms", []), d.get("top_ht", []), stats, limit=None):
            if c["period"] not in periods:
                continue
            mk = markets.get(_SCENARIO_ODDS_MARKET[c["period"]], {}) if isinstance(markets, dict) else {}
            odds = mk.get("best_odds", {}).get(c["score"])
            mp = mk.get("consensus_pct", {}).get(c["score"])
            odds = float(odds) if odds and float(odds) > 1.0 else None
            mp = round(float(mp), 2) if mp is not None else None
            ev = round((c["pct"] / 100.0 * odds - 1.0) * 100.0, 2) if odds else None
            edge = round(c["pct"] - mp, 2) if mp is not None else None
            risk, emoji, _cls = _market_risk_level(c["pct"], odds is not None, edge, ev, form_ok, coverage_ok)
            out.append({"pick": c["label"], "pct": float(c["pct"]), "odds": odds, "market_pct": mp,
                        "ev": ev, "conf": f"{emoji} {risk}"})
    return out


def build_kg_surprise_coupon(pool, mode, selected, size):
    """Her fikstürden YALNIZCA bir seçim alır (aynı maç iki kez girmez)."""
    picks, seen = [], set()
    if mode == "Dengeli Sürpriz":
        rank = lambda p: -p["pct"]
    elif mode == "Agresif Yüksek Oran":
        rank = lambda p: (-(p["odds"] or 0.0), p["pct"])
    else:
        rank = lambda p: -(p["ev"] if p["ev"] is not None else -999.0)
    for name, _home, _away, d in pool:
        match_id = (d.get("match") or {}).get("id") or name
        if match_id in seen:
            continue
        cands = _kg_coupon_candidates(d, selected)
        best = None
        if mode == "Dengeli Sürpriz":
            valid = [c for c in cands if c["pct"] >= _KG_BALANCED_MIN_PCT]
            if valid:
                best = max(valid, key=lambda c: (c["pct"], c["ev"] if c["ev"] is not None else -999.0))
        elif mode == "Agresif Yüksek Oran":
            valid = [c for c in cands if c["pct"] >= SURPRISE_MIN_PCT]
            with_odds = [c for c in valid if c["odds"]]
            if with_odds:
                best = max(with_odds, key=lambda c: c["odds"])
            elif valid:
                # Gerçek oran yok: sıralama için en düşük olasılıklı (yüksek varyanslı) seçim; oran gösterilmez.
                best = min(valid, key=lambda c: c["pct"])
        else:  # Değer Odaklı Sürpriz — gerçek oran ve pozitif EV şart
            valid = [c for c in cands if c["odds"] and c["ev"] is not None and c["ev"] > 0
                     and c["pct"] >= SURPRISE_MIN_PCT]
            if valid:
                best = max(valid, key=lambda c: c["ev"])
        if best:
            seen.add(match_id)
            picks.append(dict(best, match=name))
    picks.sort(key=rank)
    return picks[:size]


def _kg_coupon_table(picks):
    _coupon_table(picks)
    if picks and all(p["odds"] for p in picks):
        st.caption(f"Toplam oran (gerçek oranların çarpımı): {math.prod(p['odds'] for p in picks):.2f}")
    elif picks:
        st.caption("Bazı seçimlerde gerçek oran bulunamadı; toplam oran hesaplanmadı, oran uydurulmadı.")


def _kg_coupon_text(title, picks):
    lines = [title]
    for i, p in enumerate(picks, 1):
        odd = f"{p['odds']:.2f}" if p["odds"] else "oran bulunamadı"
        lines.append(f"{i}. {p['match']} | {p['pick']} | model %{p['pct']:.2f} | oran {odd}")
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════
# İDDAA'DA OYNA — kupon hazırlama, oran kontrolü ve takip
# Uygulama iddaa hesabına bağlanmaz, şifre istemez; kuponu kullanıcı onaylar.
# ══════════════════════════════════════════════════════════════════
def _iddaa_market(pick):
    """Uygulamadaki seçimi bahis sitesindeki pazar adına yakın biçimde yazar."""
    if pick in ALL_MARKETS:
        return ALL_MARKETS[pick][1]
    for mark, text in (("(1)", "Maç Sonucu: 1"), ("(X)", "Maç Sonucu: X"), ("(2)", "Maç Sonucu: 2")):
        if pick.endswith(mark):
            return text
    m = re.match(r"Çifte Şans (1X|X2|12)", pick)
    if m:
        return f"Çifte Şans: {m.group(1)[0]}-{m.group(1)[1]}"
    m = re.match(r"(İlk Yarı )?(\d\.\d) (Üst|Alt)$", pick)
    if m:
        return f"{m.group(1) or ''}{m.group(2).replace('.', ',')} Alt/Üst: {m.group(3)}"
    if pick in ("MS KG VAR", "MS KG YOK"):
        return "Karşılıklı Gol: " + ("Var" if pick.endswith("VAR") else "Yok")
    if pick.startswith("İY/MS "):
        return "İlk Yarı / Maç Sonucu: " + pick[6:]
    if re.match(r"İY \d-\d$", pick):
        return "İlk Yarı Skoru: " + pick[3:]
    if re.match(r"MS \d+-\d+$", pick):
        return "Maç Skoru: " + pick[3:]
    return {"6+ Gol": "Toplam Gol: 6+"}.get(pick, pick)


def coupon_value(picks, odds, stake, mdata=None):
    """Tek kolon (hepsi tutmalı) kuponun toplam oranı, kazancı ve beklenen net sonucu. Aynı maçtan seçimler birlikte hesaplanır."""
    m = coupon_math([dict(p, odds=o) for p, o in zip(picks, odds)], None) if mdata is None else coupon_math_fixed(picks, odds, mdata)
    chance, total = (m["chance"] if m else 0.0), math.prod(odds)
    return {"chance": chance * 100.0, "total": total, "payout": total * stake, "expected": (chance * total - 1.0) * stake}


def render_play_panel(name, picks, mdata):
    if not picks:
        return
    info = {f"{d['match']['homeTeam']['name']} — {d['match']['awayTeam']['name']}": d for d in mdata.values()}
    key = "play_" + hashlib.md5((name + "|".join(p["match"] + p["pick"] for p in picks)).encode()).hexdigest()[:12]
    with st.expander(f"📋 Kopyala, oranları kontrol et, iddaa.com'da kendin oyna ({len(picks)} maç)"):
        lines = []
        for i, p in enumerate(picks, 1):
            d = info.get(p["match"], {})
            when = _match_datetime((d.get("match") or {}).get("utcDate"))
            lines.append(f"{i}. {when.strftime('%d.%m %H:%M') if when else ''} {p['match']} ({d.get('league_name', '')})\n"
                         f"   {_iddaa_market(p['pick'])}")
        st.markdown("**1.** Listeyi kopyala, siteyi aç ve seçimleri kendi hesabında ekle.")
        st.code("\n".join(lines), language=None)
        st.link_button("🌐 iddaa.com'u aç", "https://www.iddaa.com/")
        st.markdown("**2.** Oynamadan önce sitede gördüğün oranları yaz; değip değmediğini hesaplayayım.")
        odds = []
        picks = [price_pick(p, mdata) for p in picks]
        for i, p in enumerate(picks):
            fair = 100.0 / max(p["pct"], 0.01)
            odd = st.number_input(f"{p['match']} · {_iddaa_market(p['pick'])} (en az {fair:.2f} olmalı)",
                                  min_value=1.0, value=max(1.0, float(p.get("odds") or 1.0)), step=0.05, format="%.2f", key=f"{key}_o{i}")
            odds.append(odd)
        stake = st.number_input("Kupon bedeli (TL)", min_value=1.0, value=50.0, step=10.0, key=f"{key}_stake")
        if any(o <= 1.0 for o in odds):
            st.caption("Hesap için bütün oranları gir.")
            return
        v = coupon_value(picks, odds, stake, mdata)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Toplam oran", f"{v['total']:.2f}")
        c2.metric("Tutarsa ödeme", f"{v['payout']:,.0f} TL", help="Varsa vergi kesintisi dahil değildir.")
        c3.metric("Tutma olasılığı", f"%{v['chance']:.3g}")
        c4.metric("Beklenen net", f"{v['expected']:+,.1f} TL")
        bad = [p["match"] for p, o in zip(picks, odds) if p["pct"] / 100.0 * o < 1.0]
        if v["expected"] < 0:
            st.error("Bu oranlarla kupon modele göre zararda. Oynamamak daha doğru."
                     + (f" Oranı düşük kalan: {', '.join(bad)}" if bad else ""))
        else:
            _kasa = bank_settings()
            _durum = bank_limits(store()["bets"], _kasa)
            advice = 0.0 if _durum["blocked"] else suggest_stake(v["chance"] / 100, v["total"], _kasa, bank_stats(store()["bets"], _kasa["budget"])["bank"], _durum["left"])
            st.info(f"Bu oranlarla beklenen değer artı. Kasana göre üst sınır **{advice:,.0f} TL**" + (f"; girdiğin {stake:,.0f} TL riskli, yüksek." if stake > advice else ".")
                    + ("" if value_proven() else " Ama bu tür bahisler geçmiş sınavda kârlı çıkmadı; en doğrusu önce parasız izlemek."))
        _durum = bank_limits(store()["bets"], bank_settings())
        if _durum["blocked"]:
            st.error("🛑 " + "; ".join(_durum["why"]) + ". Bugün oynama.")
        _son = [x for x in store()["bets"] if x["res"] in ("Kazandı", "Kaybetti")][-1:]
        if _son and _son[0]["res"] == "Kaybetti" and stake > _son[0]["stake"] * 1.5:
            st.warning("Son kuponun kaybetti ve tutarı artırıyorsun. Kaybı kovalamak kasayı en hızlı eriten yoldur.")
        st.markdown("**3.** Sitede oynadıysan takibe ekle.")
        if st.button("✅ Oynadım, takibe ekle", key=f"{key}_save"):
            add_bet(name, [dict(p, odds=o) for p, o in zip(picks, odds)], v["total"], stake, v["chance"], mdata)
            st.success("Takibe eklendi.")


def coupon_math_fixed(picks, odds, mdata):
    """coupon_math, ama oranlar kullanıcının girdiği değerlerle sabit."""
    m = coupon_math(picks, mdata)
    return dict(m, odds=math.prod(odds)) if m else None


def render_coupon_tracker():
    """Oynanan bahisler: otomatik ya da elle sonuçlanır, kalıcı kayıttadır."""
    render_bank()
    rows = store()["bets"]
    with st.expander("➕ Uygulama dışında oynadığın bahsi ekle"):
        c = st.columns([3, 1, 1])
        text = c[0].text_input("Açıklama", key="nb_text", placeholder="Takım A — Takım B: 2,5 Üst")
        odd = c[1].number_input("Oran", 1.01, 100000.0, 2.0, 0.05, key="nb_odds")
        stake = c[2].number_input("Tutar (TL)", 1.0, value=10.0, step=5.0, key="nb_stake")
        if st.button("Ekle", key="nb_add", disabled=not text.strip()):
            add_bet("Elle", [], odd, stake, 0.0, text=text.strip())
            st.rerun()
    up = st.file_uploader("Eski takip dosyasını yükle (kupon_takip.csv)", type=["csv"], key="cp_track_up")
    if up is not None and st.session_state.get("_track_loaded") != up.file_id:
        try:
            have = {(b["at"], b["text"]) for b in rows}
            for r in pd.read_csv(up).to_dict("records"):
                b = {"at": f"{r['Tarih']}T12:00:00+00:00", "kind": r["Kupon"], "text": r["Seçimler"], "picks": [], "odds": float(r["Oran"]),
                     "stake": float(r["Bedel"]), "chance": float(r["Olasılık %"]), "res": r["Sonuç"]}
                if (b["at"], b["text"]) not in have:
                    rows.append(b)
            st.session_state["_track_loaded"] = up.file_id
            store_save()
        except (KeyError, ValueError, TypeError) as exc:
            st.error(f"Takip dosyası okunamadı: {exc}")
    if not rows:
        st.caption("Henüz kayıtlı bahis yok.")
        return
    options = ["Bekliyor", "Kazandı", "Kaybetti", "İptal"]
    for i in sorted(range(len(rows)), key=lambda i: rows[i]["at"], reverse=True)[:40]:
        r = rows[i]
        c1, c2 = st.columns([4, 1])
        icon = {"tuttu": "✅", "tutmadı": "❌", "iptal": "➖"}
        c1.markdown(f"**{r['at'][:10]} · {r['kind']}** · {r['stake']:.0f} TL · oran {r['odds']:.2f}" + (f" · net {bet_net(r):+,.0f} TL" if r["res"] in ("Kazandı", "Kaybetti") else ""))
        c1.caption(" / ".join(f"{icon.get(p.get('res'), '⏳')} {p['match']}: {_iddaa_market(p['pick'])}" for p in r["picks"]) or r["text"])
        new = c2.selectbox("Sonuç", options, index=options.index(r["res"]) if r["res"] in options else 0, key=f"cp_res_{i}_{r['res']}")
        if new != r["res"]:
            r["res"] = new
            store_save()
            st.rerun()
    kinds = sorted({r["kind"] for r in rows if r["res"] in ("Kazandı", "Kaybetti")})
    if kinds:
        st.markdown("**Kupon türüne göre gerçek sonucun**")
        st.dataframe(pd.DataFrame([dict(zip(("Tür", "Bahis", "Kazanma %", "Net TL", "Yield %"),
                                            (k, t["n"], round(t["rate"]), round(t["net"]), round(t["yield"], 1))))
                                   for k in kinds for t in [bank_stats([r for r in rows if r["kind"] == k], bank_settings()["budget"])]]),
                     hide_index=True, use_container_width=True)
    st.download_button("⬇️ Bahislerimi indir (CSV)", pd.DataFrame([{k: v for k, v in r.items() if k != "picks"} for r in rows]).to_csv(index=False).encode("utf-8-sig"),
                       "bahislerim.csv", key="cp_track_down")


def render_coupon_section(mdata):
    _o1, _o2 = st.columns(2)
    only_upcoming = _o1.checkbox("Sadece başlamamış maçlar", value=True, key="cp_upcoming")
    partial = _o2.checkbox("Düşük verili maçları da al", value=False, key="cp_partial")
    pool = _coupon_pool(mdata, only_upcoming, partial)
    _all = list(mdata.values())
    _open = [d for d in _all if _coupon_is_upcoming(d.get("match", {}))]
    _solid = [d for d in _open if not d.get("form_partial") and not d.get("form_missing")]
    if len(pool) < 2:
        st.warning(f"{len(_all)} maçın {len(_open)} tanesi henüz başlamadı, bunların {len(_solid)} tanesinde yeterli takım formu var.")
        _diag = [d for d in st.session_state.get("_last_diagnostics", []) if str(d.get("provider", "")).startswith("Geçmiş")]
        if _diag:
            with st.expander("Form verisi neden alınamadı?"):
                for d in _diag[:60]:
                    st.caption(" · ".join(str(x) for x in (d.get("provider"), d.get("status"), d.get("detail")) if x))
        if not partial:
            # Takıma/maça özgü verisi olanlarla devam et; birbirinin aynısı genel ortalamalar kupona girmez.
            pool = [p for p in _coupon_pool(mdata, only_upcoming, True)
                    if not str(p[3].get("veri", "")).startswith("🔴")]
            if pool:
                st.warning("Kuponlar 🟠 düşük verili maçlarla hazırlandı; güvenilirliği düşüktür.")
    if not pool:
        st.info("Kupon hazırlanamadı. Maçların hepsi başladıysa ileri bir tarih seç."
                if not _open else "Kupon hazırlanamadı: bu maçların takım verisi kaynaklardan gelmedi. "
                "'🧹 Önbelleği temizle ve yeniden çek' düğmesini dene; sürerse yukarıdaki kaynak hatalarını kontrol et.")
        return
    done = [p[3] for p in pool if p[3].get("deep") and not p[3]["deep"].get("error")]
    c1, c2, c3 = st.columns([2, 1, 1], vertical_alignment="bottom")
    c1.caption(f"Kupona uygun {len(pool)} maç · {len(done)} tanesinin kadrosu incelendi, "
               f"{sum(d['deep']['home']['confirmed'] and d['deep']['away']['confirmed'] for d in done)} tanesinde ilk 11 belli")
    limit = c2.number_input("İncelenecek maç", 1, 40, 10, key="deep_limit")
    if c3.button("🔬 Derin analizi yenile", use_container_width=True, key="deep_run",
                 help="Maça yaklaşık 1 saat kala ilk 11'ler açıklanınca yeniden çalıştır."):
        st.session_state["_deep_pending"] = st.session_state["_ledger_pending"] = True
        st.rerun()
    if done:
        with st.expander("🔬 Derin analiz raporu"):
            for d in done:
                st.markdown(f"**{d['match']['homeTeam']['name']} — {d['match']['awayTeam']['name']}** ({_when_text(d['match'])})")
                st.markdown("\n".join(f"- {x}" for x in deep_lines(d)))
    tab_b, tab_p, tab_n, tab_s, tab_6, tab_k, tab_o = st.tabs(
        ["🟢 Banko", "👤 Oyuncu", "🟡 Normal", "💣 Sürpriz", "🔥 6+ Gol", "🎲 KG Sürpriz", "✍️ Kendi kuponum"])
    texts = []

    with tab_o:
        own = render_builder(pool, mdata)
        if own:
            texts.append(_coupon_text("KENDİ KUPONUM", own))
            render_play_panel("KENDİ KUPONUM", own, mdata)

    with tab_s:
        c1, c2, c3 = st.columns([2, 1, 1], vertical_alignment="bottom")
        groups = c1.multiselect("Sürpriz türleri", list(_SURPRISE_GROUPS), default=list(_SURPRISE_GROUPS), key="cp_types")
        per_type = c2.number_input("Her türden kaç maç", 1, 4, 1, key="cp_per_type")
        high = c3.toggle("Skorlar 4+ gollü olsun", value=False, key="cp_high")
        codes = [c for g in groups for c in _SURPRISE_GROUPS[g]]
        ranked = {c: rows for c, rows in rank_surprises(pool, high).items() if c in codes}
        picks = build_surprise_coupon(ranked, int(per_type))
        if not picks:
            st.info("En az bir sürpriz türü seç.")
        else:
            st.markdown("**Karışık sürpriz kuponu** — her türün en yüksek olasılıklı maçı")
            _coupon_table(picks)
            with st.expander("Olasılığı düşük ama fiyatı avantajlı olanlar"):
                cheap = [r for p in pool for r in value_rows(p[3]) if r["odds"] >= 4 and r["ev"] > 0 and r["trust"]]
                if cheap:
                    st.dataframe(pd.DataFrame([{"Maç": r["Maç"], "Bahis": r["Bahis"], "Olasılık %": round(r["p"] * 100, 1), "Oran": r["odds"], "EV %": round(r["ev"] * 100, 1),
                                                "Value": r["cls"], "Not": r["note"]} for r in sorted(cheap, key=lambda r: -r["ev"])[:15]]), hide_index=True, use_container_width=True)
                    _value_exam_note()
                else:
                    st.caption("Gerçek oranı adil orandan yüksek, 4,00 ve üzeri oranlı bahis yok. Yalnızca oranı yüksek diye bir bahis burada gösterilmez.")
            with st.expander("Her türün ilk 5 maçı"):
                for g in groups:
                    st.markdown(f"**{g}**")
                    for col, c in zip(st.columns(3), _SURPRISE_GROUPS[g]):
                        with col:
                            st.caption("Maç skoru (sıradan skorlar hariç)" if c == "MS" else _iddaa_market(c))
                            st.dataframe(pd.DataFrame([{"Maç": r["match"], "%": round(r["pct"], 1),
                                                        **({"Skor": r["pick"][3:]} if c == "MS" else {})} for r in ranked[c][:5]]),
                                         hide_index=True, use_container_width=True)
            texts.append(_coupon_text("SÜRPRİZ SİSTEM KUPONU", picks))
            n = len(picks)
            if n < 2:
                st.warning("Sistem kuponu için en az 2 uygun maç gerekiyor.")
            else:
                options = list(range(2, n + 1))
                default = [2]
                # Maç sayısı değişince eski sistem seçimi geçersiz kalmasın
                systems = st.multiselect("Sistem (kaçlı kombinasyon)", options,
                                         default=default, key=f"cp_system_{n}")
                stake = st.number_input("Kolon bedeli (TL)", min_value=1.0, value=10.0,
                                        step=1.0, key="cp_stake")
                if systems:
                    systems = sorted(systems)
                    columns = sum(math.comb(n, k) for k in systems)
                    dist = _hit_distribution([p["pct"] for p in picks])
                    chance = sum(dist[min(systems):]) * 100.0
                    c1, c2, c3 = st.columns(3)
                    c1.metric("Kolon sayısı", f"{columns:,}")
                    c2.metric("Toplam bedel", f"{columns * stake:,.0f} TL")
                    c3.metric("En az 1 kolon tutma", f"%{chance:.2f}")
                    texts[-1] += (f"\nSistem: {', '.join(map(str, systems))} | "
                                  f"Kolon: {columns} | Bedel: {columns * stake:.0f} TL")
                    st.caption("Bir kolonun tutması kâr ettiğiniz anlamına gelmez; "
                               "kazanç oranlara bağlıdır. Olasılıklar maçlar bağımsız sayılarak hesaplanır.")

        if picks:
            names = st.multiselect("Tek kolon oynanacak maçlar", [p["match"] for p in picks],
                                   default=[p["match"] for p in picks][:2], key=f"cp_single_{len(picks)}_{picks[0]['match']}")
            single = [p for p in picks if p["match"] in names]
            if single:
                _combined_caption(single)
            render_play_panel("SÜRPRİZ KUPONU", single, mdata)

    with tab_b:
        c1, c2, c3 = st.columns(3, vertical_alignment="bottom")
        size = c1.number_input("Kaç maç olsun?", min_value=2, max_value=20, value=3, step=1, key="cp_banko_n")
        min_odds = c2.slider("En düşük adil oran", 1.10, 1.50, 1.25, 0.05, key="cp_min_odds",
                             help="Bundan düşük oranlı, kazancı çok az bahisler alınmaz.")
        fill = c3.checkbox("Kontrolleri geçemeyenlerle tamamla", value=True, key="cp_fill")
        kinds = st.multiselect("Bahis türleri", BET_GROUPS, default=[g for g in BET_GROUPS if g != "Oyuncu"], key="cp_kinds")
        picks = build_banko_coupon(pool, int(size), fill, kinds or None, min_odds)
        if len(picks) < 2:
            st.info("En az 2 uygun seçim bulunamadığı için banko kuponu oluşturulmadı.")
        else:
            if len(picks) < size:
                st.warning(f"{int(size)} maç istendi, {len(picks)} uygun maç bulundu.")
            _coupon_table(picks)
            _combined_caption(picks)
            if not all(p["strong"] for p in picks):
                st.caption("🟢 banko yazmayan seçimler bütün kontrolleri geçemedi; onları banko sayma.")
            texts.append(_coupon_text("BANKO KUPONU", picks))
            render_play_panel("BANKO KUPONU", picks, mdata)
        st.caption("Form: iki takımın son maçlarının en az %60'ında tuttu · Kadro: önemli hücum eksiği yok · "
                   "Piyasa: gerçek oranlar modelle uyumlu · Fiyat: oran adil orana yakın · ➖ veri yok")

    with tab_p:
        kind = st.radio("Bahis", ["Gol atar", "1+ isabetli şut"], horizontal=True, key="cp_player_kind")
        size = st.number_input("Kaç oyuncu olsun?", min_value=1, max_value=10, value=3, step=1, key="cp_player_n")
        picks = build_player_coupon(pool, int(size), "goal" if kind == "Gol atar" else "sot")
        if not picks:
            st.info("Oyuncu bahsi için önce yukarıdan derin analizi çalıştır. Kadro verisi olmayan liglerde oyuncu bahsi çıkmaz.")
        else:
            _coupon_table(picks)
            _combined_caption(picks)
            st.caption("En güçlü golcülerin bile gol olasılığı genelde %50'nin altındadır. İlk 11 açıklanınca derin analizi yenile.")
            texts.append(_coupon_text("OYUNCU KUPONU", picks))
            render_play_panel("OYUNCU KUPONU", picks, mdata)

    with tab_n:
        size = st.number_input("Normal kuponda kaç maç olsun?", min_value=2,
                               max_value=20, value=4, step=1, key="cp_normal_n")
        picks = build_normal_coupon(pool, int(size))
        if len(picks) < 2:
            st.info("Normal kupon için en az 2 uygun maç gerekiyor.")
        else:
            if len(picks) < size:
                st.warning(f"{int(size)} maç istendi, {len(picks)} uygun maç bulundu.")
            _coupon_table(picks)
            _combined_caption(picks)
            texts.append(_coupon_text("NORMAL KUPON", picks))
            render_play_panel("NORMAL KUPON", picks, mdata)

    with tab_6:
        size = st.number_input("6+ kuponunda kaç maç olsun?", min_value=2,
                               max_value=20, value=2, step=1, key="cp_six_n")
        picks = build_six_plus_coupon(pool, int(size))
        if len(picks) < 2:
            st.info("6+ kuponu için en az 2 uygun maç gerekiyor.")
        else:
            if len(picks) < size:
                st.warning(f"{int(size)} maç istendi, {len(picks)} uygun maç bulundu.")
            _coupon_table(picks)
            _combined_caption(picks)
            texts.append(_coupon_text("6+ GOL KUPONU", picks))
            render_play_panel("6+ GOL KUPONU", picks, mdata)

    with tab_k:
        chosen_k = st.multiselect("Kupona girebilecek bahisler", list(_KG_COUPON_MARKETS),
                                  default=list(_KG_COUPON_MARKETS), key="cp_kg_markets")
        size_k = st.number_input("Kuponda en fazla kaç maç olsun?", min_value=2, max_value=20,
                                 value=6, step=1, key="cp_kg_size")
        selected_k = {_KG_COUPON_MARKETS[c] for c in chosen_k}
        if not selected_k:
            st.info("En az bir bahis türü seçin.")
        else:
            st.caption("Her fikstürden yalnızca bir seçim alınır. İY KG VAR / MS KG VAR tek birleşik bahistir (İddaa pazarı); "
                       "oran yalnızca mevcut sağlayıcılardan gelirse gösterilir, yoksa 'Oran bulunamadı' yazılır.")
            for mode, sub in zip(_KG_COUPON_MODES, st.tabs(list(_KG_COUPON_MODES))):
                with sub:
                    picks = build_kg_surprise_coupon(pool, mode, selected_k, int(size_k))
                    if not picks:
                        st.info("Bu modda koşulları sağlayan seçim yok."
                                + (" (Değer odaklı mod için gerçek oran ve pozitif EV gerekir.)"
                                   if mode == "Değer Odaklı Sürpriz" else ""))
                    else:
                        _kg_coupon_table(picks)
                        _combined_caption(picks)
                        texts.append(_kg_coupon_text(f"KG SÜRPRİZ KUPONU — {mode.upper()}", picks))
                        render_play_panel(f"KG SÜRPRİZ — {mode}", picks, mdata)

    if texts:
        st.download_button("⬇️ Kuponları indir (.txt)", "\n\n".join(texts),
                           file_name="kuponlar.txt", key="cp_download")


# ══════════════════════════════════════════════════════════════════
# ANA EKRAN — sekmeler
# ══════════════════════════════════════════════════════════════════
def _when_text(match):
    when = _match_datetime(match.get("utcDate"))
    return when.strftime("%d.%m %H:%M") if when else ""


def render_match_summary(d):
    """Seçili maçın tek bakışta özeti."""
    st_, m = d["stats"], d["match"]
    st.markdown(f"#### {m['homeTeam']['name']} — {m['awayTeam']['name']}")
    st.caption(f"{_when_text(m)} · {d.get('league_name', '')} · Veri: {d.get('veri', '')}")
    combos = dict(st_.get("combos", []))
    final = {k: v * 100 for k, v in model_probs(d)["final"].items()}  # bütün ekranlarda aynı yüzde
    st_ = dict(st_, p1=final.get("MS 1", 0), px=final.get("MS X", 0), p2=final.get("MS 2", 0), u25=final.get("2.5 Üst", 0), kg=final.get("MS KG VAR", 0), u6=final.get("6+ Gol", 0))
    ht = lambda h, a: score_probability(d.get("top_ht", []), h, a)
    best = standout_score(d.get("top_ms")) or (0, 0, 0)
    groups = (
        (("Maç sonucu 1", st_.get("p1", 0)), ("Beraberlik X", st_.get("px", 0)), ("Maç sonucu 2", st_.get("p2", 0)),
         ("2,5 Üst", st_.get("u25", 0)), ("Karşılıklı gol", st_.get("kg", 0)), (f"Öne çıkan skor {best[0]}-{best[1]}", best[2])),
        (("İlk yarı 2-1", ht(2, 1)), ("İlk yarı 1-2", ht(1, 2)), ("İlk yarı 2-2", ht(2, 2)),
         ("Dönüş 2/1", combos.get("2/1", 0)), ("Dönüş 1/2", combos.get("1/2", 0)), ("6+ gol", st_.get("u6", 0))),
    )
    top = ", ".join(f"{h}-{a} (%{p:.0f})" for (h, a), p in d.get("top_ms", [])[:5])
    if d.get("hxg") is not None:
        st.caption(f"Beklenen gol: {d['hxg']:.1f} - {d['axg']:.1f} · En sık skorlar: {top}")
    for group in groups:
        stat_grid([(label, f"%{float(value or 0):.1f}") for label, value in group])


_has_data = bool(st.session_state.matches and st.session_state.mdata)
if _has_data:
    _vals = list(st.session_state.mdata.values())
    _scope = st.session_state.get("_fetched_scope")
    if _scope and _scope != (str(sel_date), sel_label):
        st.info("Tarih veya lig değişti. Yeni sonuçlar için **Maçları Çek**'e bas.")

if _has_data and st.session_state.pop("_deep_pending", False):
    try:
        run_deep_analysis(deep_targets(_coupon_pool(st.session_state.mdata, True), int(st.session_state.get("deep_limit", 10))))
    except Exception as exc:  # derin analiz aksarsa temel tahminler kalır
        st.warning(f"Derin analiz tamamlanamadı ({type(exc).__name__}); kuponlar kadro bilgisi olmadan hazırlandı.")

if _has_data and st.session_state.pop("_ledger_pending", False):
    _pool = _coupon_pool(st.session_state.mdata, True)
    if _pool:
        ledger_record({
            "🟢 Banko": build_banko_coupon(_pool, 3), "🟡 Normal": build_normal_coupon(_pool, 4),
            "👤 Oyuncu": build_player_coupon(_pool, 3),
            "💣 Sürpriz": build_surprise_coupon(rank_surprises(_pool), 1), "🔥 6+ Gol": build_six_plus_coupon(_pool, 2),
            "🎲 KG Sürpriz": build_kg_surprise_coupon(_pool, "Dengeli Sürpriz", {"kg_combo"}, 4),
        }, st.session_state.mdata, *st.session_state["_fetched_scope"])
    try:
        settle_store()  # önceki günlerin sonuçları
        record_predictions(st.session_state.mdata)
    except Exception as exc:
        st.warning(f"Tahmin defteri güncellenemedi ({type(exc).__name__}).")

home_metrics(st.session_state.mdata if _has_data else {})
tab_radar, tab_coupon, tab_scan, tab_match, tab_track, tab_perf, tab_test = st.tabs(
    ["🎯 Fırsat radarı", "🧾 Kuponlar", "📊 Maç tarama", "⚽ Maç detayı", "💰 Kasa ve takip", "📊 Performans", "📈 Geçmiş testi"])
_START_HINT = "Yukarıdan tarih ve lig seçip **🔍 Maçları Çek** düğmesine bas."

with tab_radar:
    if _has_data:
        render_radar(st.session_state.mdata)
    else:
        st.info(_START_HINT)

with tab_perf:
    render_performance()

with tab_coupon:
    if _has_data:
        render_coupon_section(st.session_state.mdata)
    else:
        st.info(_START_HINT)

with tab_scan:
    if not _has_data:
        st.info(_START_HINT)
    else:
        st.caption("Sütun başlığına tıklayarak sıralayabilirsin. Öne çıkan skor: bu maçta ortalama bir maça göre daha çok beklenen skor.")
        _screen_rows = []
        for _mid, _d in st.session_state.mdata.items():
            _m = _d["match"]
            _hn = _m["homeTeam"]["name"]; _an = _m["awayTeam"]["name"]
            _stats = _d.get("stats", {})
            _top_ht = _d.get("top_ht", [])
            _ht21 = _ht_score_pct(_top_ht, 2, 1)
            _ht12 = _ht_score_pct(_top_ht, 1, 2)
            _ht22 = _ht_score_pct(_top_ht, 2, 2)
            _ms33 = score_probability(_d.get("top_ms", []), 3, 3)
            _rev21 = _stats.get("rev21", 0)
            _rev12 = _stats.get("rev12", 0)
            try:
                _ranked = build_confidence_ranked_picks(
                    _stats, _d.get("odds_analysis"), _d.get("hf", {}), _d.get("af", {}),
                    _d.get("h2h", {}), _hn, _an, pattern_data=_d.get("pattern_data")
                )
            except Exception:
                _ranked = []
            _top_pick = next((p for p in _ranked if p.get("label") == "GÜÇLÜ"), None)
            _variance_score = max(_ht21, _ht12, _ht22, _rev21, _rev12, _ms33)
            _surprise_candidates = build_surprise_scenarios(_d.get("top_ms", []), _top_ht, _stats)
            _etiket = classify_scan_bucket(
                bool(not _d.get("form_missing") and _stats.get("model_available", False)),
                bool(_top_pick), _variance_score, threshold=5.0
            )
            if _d.get("form_partial"):
                _etiket = "🔴 DÜŞÜK VERİ"
            _screen_rows.append({
                "Saat": _when_text(_m),
                "Lig": f"{_TR_COUNTRY.get(_d.get('league_country'), _d.get('league_country', ''))} · {_d.get('league_name', '')}",
                "Maç": f"{_hn} — {_an}",
                "İY 2-1 %": _ht21, "İY 1-2 %": _ht12, "İY 2-2 %": _ht22,
                "Beklenen gol": (f"{_d['hxg']:.1f} - {_d['axg']:.1f}" if _d.get("hxg") is not None else "—"),
            "Öne çıkan skor": ("%d-%d (%%%.0f)" % _so if (_so := standout_score(_d.get("top_ms"))) else "—"),
                "MS 3-3 %": round(_ms33, 3),
                "Dönüş 2/1 %": _rev21, "Dönüş 1/2 %": _rev12,
                "En Güçlü Bahis": (f"{_top_pick['market']} (%{_top_pick['pct']:.0f})"
                                   if _top_pick else "-"),
                "Etiket": _etiket,
                "Veri": _d.get("veri", ""),
                "_mid": _mid,
            })

        _c1, _c2 = st.columns([2, 1])
        with _c1:
            _filter_pick = st.radio(
                "Filtre",
                ["Tümü", "🟢 Banko", "🟡 Normal", "💣 Sürpriz", "🔴 Düşük veri"],
                horizontal=True, key="screen_filter"
            )
        with _c2:
            _sort_key = st.selectbox(
                "Sırala",
                ["İY 2-1 %", "İY 1-2 %", "İY 2-2 %", "MS 3-3 %", "Dönüş 2/1 %", "Dönüş 1/2 %"],
                key="screen_sort"
            )

        if _filter_pick.startswith("🟢"):
            _filtered = [r for r in _screen_rows if r["Etiket"].startswith("🟢")]
        elif _filter_pick.startswith("🟡"):
            _filtered = [r for r in _screen_rows if r["Etiket"].startswith("🟡")]
        elif _filter_pick.startswith("💣"):
            _filtered = [r for r in _screen_rows if r["Etiket"].startswith("💣")]
        elif _filter_pick.startswith("🔴"):
            _filtered = [r for r in _screen_rows if r["Etiket"].startswith(("🔴", "⚪"))]
        else:
            _filtered = list(_screen_rows)

        for r in _filtered:
            if r["Etiket"].startswith("⚪"):
                for c in [c for c in r if c.endswith("%")]:
                    r[c] = None
        _filtered.sort(key=lambda r: -(r[_sort_key] or 0))

        if _filtered:
            _df = pd.DataFrame([{k: v for k, v in r.items() if k != "_mid"} for r in _filtered])
            st.dataframe(_df, use_container_width=True, hide_index=True, height=min(620, 38 + 35 * len(_df)),
                         column_config={c: st.column_config.NumberColumn(c.replace(" %", ""), format="%.1f%%")
                                        for c in _df.columns if c.endswith(" %")})
            st.caption(f"{len(_filtered)} / {len(_screen_rows)} maç gösteriliyor.")
        else:
            st.info("Bu filtreye uyan maç yok.")



with tab_match:
    if not _has_data:
        st.info(_START_HINT)
    else:
        _lg = lambda x: st.session_state.mdata.get(x["id"], {}).get("league_name") or "Diğer"
        _names = list(dict.fromkeys(_lg(x) for x in st.session_state.matches))
        _f1, _f2 = st.columns([1, 2])
        _pick = _f1.selectbox("Lig", ["Tümü"] + _names, key="list_league")
        _shown = [x for x in st.session_state.matches if _pick in ("Tümü", _lg(x))]
        _idx = _f2.selectbox("Maç", range(len(_shown)), key=f"list_match_{_pick}",
                             format_func=lambda i: f"{_when_text(_shown[i])}  {_shown[i]['homeTeam']['name']} — {_shown[i]['awayTeam']['name']}")
        _sel = st.session_state.mdata.get(_shown[_idx]["id"], {})
        if _sel.get("stats", {}).get("model_available"):
            render_match_summary(_sel)
        st.markdown("**💰 Bütün bahisler ve değer**")
        render_value_detail(_sel)
        render_deep(_sel)
        render_prematch(_sel)
        for m in [_shown[_idx]]:
            mid=m["id"]
            hn=m["homeTeam"]["name"]
            an=m["awayTeam"]["name"]
            _dt_tr=_match_datetime(m.get("utcDate"))
            utc=_dt_tr.strftime("%Y-%m-%d %H:%M") if _dt_tr else ""
            done=mid in st.session_state.analyses
            d=st.session_state.mdata.get(mid,{})
            _odds_chip = ""
            _d_oa = st.session_state.mdata.get(mid,{}).get("odds_analysis")
            if _d_oa:
                _src = _d_oa.get("_source","")
                _prov = odds_provenance(_src)
                _chip_color = "#3ecf7a" if _prov["is_real"] else "#f5a623"
                _src_label = _src if _prov["is_real"] else "TAHMİN — gerçek oran yok"
                _odds_chip = (f' · {_prov["icon"]} '
                              f'<span style="color:{_chip_color}">1:{_d_oa["o1"]} X:{_d_oa["ox"]} 2:{_d_oa["o2"]}</span> '
                              f'<span style="color:#9ab2c8;font-size:.7em">({_src_label})</span>')
            with st.expander("Ayrıntılı analiz", expanded=True):
                if d:
                    if d.get("form_missing"):
                        st.error("🚫 Form verisi eksik olduğu için skor olasılığı ve bahis sınıflandırması hesaplanmadı. Sabit xG / varsayılan skor kullanılmadı. API kotasını, takım formu kaynağını veya tarih seçimini kontrol et.")
                        if d.get("raw_odds"):
                            _ro = d["raw_odds"]
                            st.caption(f"Modelden bağımsız ham oran verisi: 1={_ro.get('o1', '—')} · X={_ro.get('ox', '—')} · 2={_ro.get('o2', '—')} · Kaynak={_ro.get('source', 'belirtilmemiş')}")
                    if d.get("form_partial"):
                        st.warning("🔴 Bu maçta takımlardan en az birinin formu bulunamadı; olasılıklar lig ortalamasıyla tamamlandı. Güvenilirliği düşüktür.")
                    if d.get("league_name"):
                        _dq = d.get("data_quality")
                        _dq_txt = f" &nbsp;·&nbsp; 📊 Veri Kalitesi %{_dq:.0f}" if _dq is not None else ""
                        st.caption(f"🏆 {d['league_name']}  ·  🌍 {d.get('league_country','')}  "
                                   f"·  📅 Sezon {d.get('league_season','?')}{_dq_txt}")
                    hxg = d.get("hxg",0)
                    axg = d.get("axg",0)
                    hf  = d.get("hf",{})
                    af  = d.get("af",{})
                    h2  = d.get("h2h",{})
                    oa  = d.get("odds_analysis")
                    pd_ = d.get("pattern_data")

                    if oa:
                        _src      = oa.get("_source","")
                        _prov_e   = odds_provenance(_src)
                        _is_est   = not _prov_e["is_real"]
                        _src_icon = _prov_e["icon"]
                        _warn_txt = ' <span style="color:#f5a623;font-weight:700">⚠️ Gerçek oran yok — bu oranlar model tahminidir</span>' if _is_est else ''
                        odds_txt = (f' &nbsp;·&nbsp; <b style="color:#f5a623">1:{oa["o1"]} X:{oa["ox"]} 2:{oa["o2"]}</b>'
                                    f' <span style="color:#9ab2c8;font-size:.85em">({_src_icon})</span>{_warn_txt}')
                    else:
                        odds_txt = ' &nbsp;·&nbsp; <span style="color:#9ab2c8">Oran çekilemedi</span>'
                    st.markdown(
                        f'<div style="font-size:.75rem;color:#9ab2c8;padding:6px 0;border-bottom:1px solid #1c2e44;margin-bottom:8px">'
                        f'xG: <b style="color:#4c9eff">{hxg if hxg is not None else "Veri yok"}</b>–<b style="color:#ff7070">{axg if axg is not None else "Veri yok"}</b>'
                        f' &nbsp;·&nbsp; {hn}: <b style="color:#a8c4d8">{hf.get("form_str","?") if hf else "?"}</b>'
                        f' &nbsp;·&nbsp; {an}: <b style="color:#a8c4d8">{af.get("form_str","?") if af else "?"}</b>'
                        f' &nbsp;·&nbsp; H2H: {h2.get("hw",0)}G-{h2.get("dr",0)}B-{h2.get("aw",0)}M'
                        f'{odds_txt}</div>', unsafe_allow_html=True)

                    if oa:
                        render_odds_panel(oa, hn, an, d.get("stats",{}))

                    if pd_ and oa:
                        render_pattern_panel(pd_, oa.get("o1",0), oa.get("ox",0), oa.get("o2",0), hn, an,
                                             odds_source=oa.get("_source","football-data.co.uk"))
                    elif not oa:
                        st.info("💡 Oran verisi bulunamadı. Lig fixtures.csv'de bu maç yoksa sonraki hafta güncellenir.")

                    render_special_market_panel(d.get("score_model"), d.get("special_odds"))
                    render_btts_panel(d.get("stats", {}), d.get("btts_odds"), d.get("hf", {}), d.get("af", {}),
                                      d.get("h2h", {}), d.get("pattern_data"))

                    if d.get("form_missing") or not d.get("stats", {}).get("model_available", False):
                        st.info("Bu maç için BANKO / NORMAL / SÜRPRİZ ve skor tablosu kapalı: gerçek form verisi gelmeden tahmin üretilmez.")
                    elif not done:
                        if st.button("🤖 Analiz Et", key=f"btn_{mid}", type="primary"):
                            with st.spinner(f"🦙 Groq: {hn}–{an}..."):
                                st.session_state.analyses[mid] = groq_call(d["prompt"])
                            st.rerun()
                    else:
                        try:
                            render_vs_ui(
                                d["match"],d["hf"],d["af"],d["h2h"],
                                d["hxg"],d["axg"],d["h_htxg"],d["a_htxg"],
                                d["stats"],d["top_ms"],d["top_ht"],
                                d["h_stand"],d["a_stand"],d["h_sc"],d["a_sc"],
                                st.session_state.analyses[mid],
                                odds_analysis=oa,
                                pattern_data=pd_,
                            )
                        except Exception as _e:
                            st.error(f"UI render hatası: {_e}")
                            st.markdown(
                                f'<div style="background:#060d1c;border:1px solid #1a2e4a;border-radius:10px;'
                                f'padding:1.2rem;font-size:.83rem;color:#c0cfe0;white-space:pre-wrap;'
                                f'max-height:600px;overflow-y:auto;font-family:monospace">'
                                f'{st.session_state.analyses[mid]}</div>',
                                unsafe_allow_html=True
                            )

        if GROQ_KEY and not _GROQ_KEY_IS_ORG_ID:
            all_btn = st.button("🤖 Bütün maçlara AI analizi yaz (uzun sürer)", key="all_ai")
            if all_btn:
                if not st.session_state.mdata:
                    st.warning("Önce Maçları Çek!")
                else:
                    items=list(st.session_state.mdata.items())
                    bar2=st.progress(0)
                    for i,(mid,d) in enumerate(items):
                        hn=d["match"]["homeTeam"]["name"]
                        an=d["match"]["awayTeam"]["name"]
                        bar2.progress(i/len(items),text=f"({i+1}/{len(items)}) {hn}–{an}")
                        if d.get("form_missing") or not d.get("prompt"):
                            st.info(f"{hn}–{an}: veri yetersiz, model tahmini atlandı.")
                            continue
                        result = groq_call(d["prompt"])
                        st.session_state.analyses[mid] = result
                        if i < len(items) - 1:
                            time.sleep(8)
                    bar2.progress(1.0)
                    time.sleep(0.3)
                    bar2.empty()
                    st.success("✅ Tümü tamamlandı!")


with tab_track:
    st.markdown("#### 💰 Gerçekten oynadıklarım")
    render_coupon_tracker()
    st.divider()
    render_ledger()

with tab_test:
    render_model_card(st.session_state.get("_engine"))
    render_value_exam(st.session_state.get("_engine"))
    st.divider()
    st.markdown("#### Model geçmişte ne kadar tuttu?")
    st.caption("Tahminler sadece maç tarihinden önceki sonuçlarla üretilir. Böylece gelecek sonuçları geçmiş tahminlere sızdırmayan kronolojik test yapılır.")
    auto_col, info_col = st.columns([1, 1.5])
    with auto_col:
        _auto_couk = (_CSV_HT.get((sel_league_obj or {}).get("curated_key"))
                      or (FD_ORG_TO_COUK.get(sel_code) if sel_code else None))
        _auto_btn = st.button(
            f"📥 Seçili ligde son {n_seasons} sezonu indir ve test et",
            key="walk_forward_auto_history",
            use_container_width=True,
            disabled=not bool(_auto_couk),
        )
    with info_col:
        if _auto_couk:
            st.caption(f"Kaynak: football-data.co.uk · lig kodu {_auto_couk}. İndirme yalnızca düğmeye basınca yapılır.")
        else:
            st.caption("Otomatik tarihsel test için football-data.co.uk tarafından desteklenen bir lig seçin veya aşağıya CSV yükleyin.")
    if _auto_btn and _auto_couk:
        try:
            with st.spinner(f"{sel_label} için {n_seasons} sezon geçmiş verisi alınıyor ve kronolojik test çalıştırılıyor..."):
                _historical_rows = fetch_all_seasons(_auto_couk, n_seasons)
                if _historical_rows:
                    _historical_result = walk_forward_backtest(pd.DataFrame(_historical_rows))
                    st.session_state["walk_forward_auto_history_result"] = {
                        "signature": (_auto_couk, n_seasons), "result": _historical_result,
                        "league": sel_label, "seasons": n_seasons,
                    }
                else:
                    st.session_state["walk_forward_auto_history_result"] = {
                        "signature": (_auto_couk, n_seasons),
                        "result": {"error": "Geçmiş kaynak veri alınamadı. Ağ, kaynak veya lig kodunu kontrol edin."},
                        "league": sel_label, "seasons": n_seasons,
                    }
        except Exception as _auto_bt_exc:
            st.session_state["walk_forward_auto_history_result"] = {
                "signature": (_auto_couk, n_seasons),
                "result": {"error": f"Otomatik geçmiş test başarısız: {_auto_bt_exc}"},
                "league": sel_label, "seasons": n_seasons,
            }
    _auto_state = st.session_state.get("walk_forward_auto_history_result")
    if _auto_state and _auto_state.get("signature") == (_auto_couk, n_seasons):
        _render_walk_forward_result(
            _auto_state.get("result", {}),
            f"Otomatik tarihsel test · {_auto_state.get('league')} · {_auto_state.get('seasons')} sezon",
        )
    st.divider()
    st.caption("Alternatif: football-data.co.uk biçimindeki CSV dosyanızı yükleyin. Tarih, takım ve skor sütunları zorunludur; B365H/B365D/B365A benzeri oran sütunları varsa ROI ayrıca ölçülür.")
    backtest_file = st.file_uploader("Geçmiş maç CSV", type=["csv"], key="walk_forward_backtest_csv")
    if backtest_file is not None:
        try:
            _bt_df = pd.read_csv(backtest_file)
            if len(_bt_df.columns) <= 1:
                backtest_file.seek(0)
                _bt_df = pd.read_csv(backtest_file, sep=";")
            with st.spinner("Geçmiş maçlar kronolojik olarak test ediliyor..."):
                _bt = walk_forward_backtest(_bt_df)
            _render_walk_forward_result(_bt, "Yüklenen CSV test sonucu")
        except Exception as _bt_exc:
            st.error(f"CSV okunamadı veya test başarısız: {_bt_exc}")


