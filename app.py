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

st.set_page_config(page_title="⚽ BetAnalyst Pro", page_icon="⚽",
                   layout="wide", initial_sidebar_state="expanded")

import os

_SECRET_LOAD_ERROR = None
_SECRET_STATUS = {}

# API anahtarları kaynak koduna gömülmez. Streamlit Cloud → Manage app → Settings → Secrets
# veya ortam değişkenleri üzerinden eklenmelidir. Sohbette/kodda açığa çıkan anahtarları yenileyin.
_EMBEDDED_KEY_FALLBACKS = {
    # Not: Bu anahtarlar kaynak kodunda açıkça görünür. Depoyu/paylaşımı özel tutun.
    # API-Football hesabı askıya alınmışsa bu anahtar otomatik olarak atlanır.
    # Güvenlik: anahtarları kaynak koda yazmayın; Streamlit Secrets / ortam değişkeni kullanın.
    "AF_KEY": "",
    "FD_KEY": "",
    "GROQ_KEY": "",
    "ODDS_API_KEY": "",
    "API_NINJAS_KEY": "",
    "HIGHLIGHTLY_KEY": "",
    "RAPIDAPI_KEY": "",
}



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
