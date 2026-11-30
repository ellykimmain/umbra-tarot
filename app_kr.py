import smtplib
import html
import os
import random
import re
import time
import requests

from datetime import datetime, timedelta
from email.mime.text import MIMEText
from zoneinfo import ZoneInfo

import streamlit as st
from google import genai
from streamlit_oauth import OAuth2Component, StreamlitOauthError
from supabase import create_client, Client


# =========================================================
# 기본 설정
# =========================================================

KST = ZoneInfo("Asia/Seoul")


def now_kst():
    return datetime.now(KST)


def today_kst():
    return now_kst().strftime("%Y-%m-%d")


# =========================================================
# Supabase DB
# =========================================================

SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_SERVICE_ROLE_KEY"]
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

ADMIN_EMAIL = "ellykimmain@gmail.com"


# =========================================================
# 사주 라이브러리
# =========================================================

try:
    import sxtwl
    SAJU_AVAILABLE = True
except ImportError:
    SAJU_AVAILABLE = False


GAN_H = ['甲','乙','丙','丁','戊','己','庚','辛','壬','癸']
ZHI_H = ['子','丑','寅','卯','辰','巳','午','未','申','酉','戌','亥']

TIME_TO_ZHI = {
    "00:00": 0, "00:30": 0,
    "01:00": 1, "01:30": 1, "02:00": 1, "02:30": 1,
    "03:00": 2, "03:30": 2, "04:00": 2, "04:30": 2,
    "05:00": 3, "05:30": 3, "06:00": 3, "06:30": 3,
    "07:00": 4, "07:30": 4, "08:00": 4, "08:30": 4,
    "09:00": 5, "09:30": 5, "10:00": 5, "10:30": 5,
    "11:00": 6, "11:30": 6, "12:00": 6, "12:30": 6,
    "13:00": 7, "13:30": 7, "14:00": 7, "14:30": 7,
    "15:00": 8, "15:30": 8, "16:00": 8, "16:30": 8,
    "17:00": 9, "17:30": 9, "18:00": 9, "18:30": 9,
    "19:00": 10, "19:30": 10, "20:00": 10, "20:30": 10,
    "21:00": 11, "21:30": 11, "22:00": 11, "22:30": 11,
    "23:00": 0, "23:30": 0,
}

# 오행 매핑 (천간 10 / 지지 12)
STEM_ELEMENT = ["목", "목", "화", "화", "토", "토", "금", "금", "수", "수"]
BRANCH_ELEMENT = ["수", "토", "목", "목", "토", "화", "화", "토", "금", "금", "토", "수"]
ELEMENT_ORDER = ["목", "화", "토", "금", "수"]

# 상생(生) / 상극(剋) 관계: A 기운이 B 기운을 살린다 / 누른다
SAENG = {"목": "화", "화": "토", "토": "금", "금": "수", "수": "목"}
GEUK = {"목": "토", "토": "수", "수": "화", "화": "금", "금": "목"}

# 지지 관계: 충(정면 충돌) / 육합(묶여 합을 이룸)
ZHI_CHUNG = {
    0: 6, 6: 0, 1: 7, 7: 1, 2: 8, 8: 2,
    3: 9, 9: 3, 4: 10, 10: 4, 5: 11, 11: 5,
}
ZHI_YUKHAP = {
    0: 1, 1: 0, 2: 11, 11: 2, 3: 10, 10: 3,
    4: 9, 9: 4, 5: 8, 8: 5, 6: 7, 7: 6,
}


def zhi_relation_text(zhi_a, zhi_b):
    """두 지지의 관계를 우리말로 돌려준다(충/육합/없음)."""

    if ZHI_CHUNG.get(zhi_a) == zhi_b:
        return "충(정면으로 부딪히는 기운)"

    if ZHI_YUKHAP.get(zhi_a) == zhi_b:
        return "육합(서로 묶여 합을 이루는 기운)"

    return None


def get_element_profile(saju):
    """사주 간지의 오행 분포를 센다(6자 또는 8자).

    천간·지지를 같은 무게로 단순 계수한다. 강약을 판정하는 정밀한
    득령·득지 계산이 아니라, 과다/결핍 오행을 드러내는 용도다.
    """

    if not saju:
        return None

    pillars = [saju["year"], saju["month"], saju["day"]]

    if saju.get("hour"):
        pillars.append(saju["hour"])

    counts = {element: 0 for element in ELEMENT_ORDER}

    try:
        for pillar in pillars:
            stem, branch = pillar[0], pillar[1]

            if stem in GAN_H:
                counts[STEM_ELEMENT[GAN_H.index(stem)]] += 1

            if branch in ZHI_H:
                counts[BRANCH_ELEMENT[ZHI_H.index(branch)]] += 1

    except Exception:
        return None

    total = sum(counts.values())

    if total == 0:
        return None

    top_count = max(counts.values())

    return {
        "counts": counts,
        "total": total,
        "dominant": [e for e in ELEMENT_ORDER if counts[e] == top_count],
        "excess": [e for e in ELEMENT_ORDER if counts[e] >= 3],
        "missing": [e for e in ELEMENT_ORDER if counts[e] == 0],
    }


def format_element_line(profile):
    """오행 분포를 프롬프트용 한 줄로 만든다."""

    if not profile:
        return ""

    counts = profile["counts"]
    head = " · ".join(f"{e} {counts[e]}" for e in ELEMENT_ORDER)

    notes = []

    if profile["excess"]:
        notes.append(f"{'·'.join(profile['excess'])} 기운 과다")

    if profile["missing"]:
        notes.append(f"{'·'.join(profile['missing'])} 기운 결핍")

    if not profile["excess"] and not profile["missing"]:
        if len(profile["dominant"]) == 1 and counts[profile["dominant"][0]] >= 2:
            notes.append(f"{profile['dominant'][0]} 기운이 상대적으로 강함")
        else:
            notes.append("다섯 기운이 비교적 고르게 퍼져 있음")

    return f"({profile['total']}자 기준) {head} → {' / '.join(notes)}"


def get_seun_lines(saju, date_str=None):
    """해당 날짜가 속한 세운(그 해의 기둥)과 명식 일지·월지의 관계를 만든다."""

    if not SAJU_AVAILABLE or not saju:
        return []

    try:
        if date_str:
            y, m, d = (int(part) for part in date_str.split("-"))
        else:
            today = now_kst()
            y, m, d = today.year, today.month, today.day

        day = sxtwl.fromSolar(y, m, d)
        yg = day.getYearGZ()

        seun_stem = GAN_H[yg.tg]
        seun_zhi = ZHI_H[yg.dz]

        day_zhi_idx = ZHI_H.index(saju["day"][1])
        month_zhi_idx = ZHI_H.index(saju["month"][1])

        lines = [f"[{y}년 세운] {seun_stem}{seun_zhi}"]

        for label, idx in (
            (f"일지 {saju['day'][1]}", day_zhi_idx),
            (f"월지 {saju['month'][1]}", month_zhi_idx),
        ):
            relation = zhi_relation_text(yg.dz, idx)

            if relation:
                lines.append(f"- 세운의 {seun_zhi} 기운과 {label}: {relation}")
            else:
                lines.append(f"- 세운의 {seun_zhi} 기운과 {label}: 직접적인 충·합은 없음")

        day_master_element = STEM_ELEMENT[GAN_H.index(saju["day_master"])]
        seun_element = STEM_ELEMENT[yg.tg]

        if seun_element == day_master_element:
            stem_note = "같은 기운이 겹쳐 힘이 세지는 해"
        elif SAENG.get(seun_element) == day_master_element:
            stem_note = "세운의 기운이 일간을 살려 밀어주는 해"
        elif SAENG.get(day_master_element) == seun_element:
            stem_note = "일간의 기운이 새어 나가 체력이 분산되는 해"
        elif GEUK.get(seun_element) == day_master_element:
            stem_note = "세운의 기운이 일간을 눌러 압박이 들어오는 해"
        else:
            stem_note = "일간이 세운의 기운을 눌러 통제하는 해"

        lines.append(
            f"- 세운 천간의 {seun_element} 기운과 일간의 {day_master_element} 기운: {stem_note}"
        )

        return lines

    except Exception:
        return []


def get_saju_data(year, month, day, hour_index=None):
    """사주 3주/4주를 계산한다.

    hour_index가 None이면 출생시간을 모르는 것으로 보고 시주를 만들지 않는다.
    (시간을 모르는데 자시(子時)로 임의 배정하면 시주와 일진 해석이 모두 틀어진다.)
    """

    if not SAJU_AVAILABLE:
        return None

    try:
        d = sxtwl.fromSolar(year, month, day)
        yg, mg, dg = d.getYearGZ(), d.getMonthGZ(), d.getDayGZ()

        start_map = {
            0: 0, 5: 0,
            1: 2, 6: 2,
            2: 4, 7: 4,
            3: 6, 8: 6,
            4: 8, 9: 8,
        }

        saju = {
            "year": f"{GAN_H[yg.tg]}{ZHI_H[yg.dz]}",
            "month": f"{GAN_H[mg.tg]}{ZHI_H[mg.dz]}",
            "day": f"{GAN_H[dg.tg]}{ZHI_H[dg.dz]}",
            "hour": None,
            "day_master": GAN_H[dg.tg],
        }

        if hour_index is not None and 0 <= hour_index <= 11:
            htg = (start_map[dg.tg] + hour_index) % 10
            saju["hour"] = f"{GAN_H[htg]}{ZHI_H[hour_index]}"

        return saju

    except Exception:
        return None


def get_daily_ganzhi(year, month, day):
    """해당 양력 날짜의 일진(년주·월주·일주)을 계산한다."""

    if not SAJU_AVAILABLE:
        return None

    try:
        d = sxtwl.fromSolar(int(year), int(month), int(day))
        yg, mg, dg = d.getYearGZ(), d.getMonthGZ(), d.getDayGZ()

        return {
            "year": f"{GAN_H[yg.tg]}{ZHI_H[yg.dz]}",
            "month": f"{GAN_H[mg.tg]}{ZHI_H[mg.dz]}",
            "day": f"{GAN_H[dg.tg]}{ZHI_H[dg.dz]}",
        }

    except Exception:
        return None


def format_daily_ganzhi(date_str, label="일진"):
    """'YYYY-MM-DD' 문자열에 대한 일진 문구를 프롬프트에 넣을 형태로 만든다."""

    try:
        y, m, d = (int(part) for part in date_str.split("-"))
    except Exception:
        return f"[{label}] 날짜 형식을 읽지 못했습니다. 간지를 추측하지 마라."

    gz = get_daily_ganzhi(y, m, d)

    if not gz:
        return f"[{label}] 계산할 수 없습니다. 간지를 추측하지 마라."

    return f"[{label}] {gz['year']}년 {gz['month']}월 {gz['day']}일"


# =========================================================
# 베딕 점성술
# =========================================================

try:
    from jyotishganit import calculate_birth_chart
    VEDIC_AVAILABLE = True
except ImportError:
    VEDIC_AVAILABLE = False


CITY_COORDS = {
    "서울": {"lat": 37.5665, "lon": 126.9780, "tz": 9.0},
    "대전": {"lat": 36.3504, "lon": 127.3845, "tz": 9.0},
    "대구": {"lat": 35.8714, "lon": 128.6014, "tz": 9.0},
    "부산": {"lat": 35.1796, "lon": 129.0756, "tz": 9.0},
    "제주": {"lat": 33.4996, "lon": 126.5312, "tz": 9.0},
    "뉴욕": {"lat": 40.7128, "lon": -74.0060, "tz": -5.0},
    "로스앤젤레스": {"lat": 34.0522, "lon": -118.2437, "tz": -8.0},
    "시카고": {"lat": 41.8781, "lon": -87.6298, "tz": -6.0},
    "시애틀": {"lat": 47.6062, "lon": -122.3321, "tz": -8.0},
    "런던": {"lat": 51.5074, "lon": -0.1278, "tz": 0.0},
    "맨체스터": {"lat": 53.4808, "lon": -2.2426, "tz": 0.0},
    "에든버러": {"lat": 55.9533, "lon": -3.1883, "tz": 0.0},
    "도쿄": {"lat": 35.6762, "lon": 139.6503, "tz": 9.0},
    "오사카": {"lat": 34.6937, "lon": 135.5023, "tz": 9.0},
    "교토": {"lat": 35.0116, "lon": 135.7681, "tz": 9.0},
    "시드니": {"lat": -33.8688, "lon": 151.2093, "tz": 10.0},
    "멜버른": {"lat": -37.8136, "lon": 144.9631, "tz": 10.0},
    "브리즈번": {"lat": -27.4698, "lon": 153.0251, "tz": 10.0},
    "토론토": {"lat": 43.6510, "lon": -79.3470, "tz": -5.0},
    "밴쿠버": {"lat": 49.2827, "lon": -123.1207, "tz": -8.0},
    "몬트리올": {"lat": 45.5017, "lon": -73.5673, "tz": -5.0},
    "기타": {"lat": 37.5665, "lon": 126.9780, "tz": 9.0},
}


SIGN_KR = {
    "Aries": "양자리",
    "Taurus": "황소자리",
    "Gemini": "쌍둥이자리",
    "Cancer": "게자리",
    "Leo": "사자자리",
    "Virgo": "처녀자리",
    "Libra": "천칭자리",
    "Scorpio": "전갈자리",
    "Sagittarius": "사수자리",
    "Capricorn": "염소자리",
    "Aquarius": "물병자리",
    "Pisces": "물고기자리",
}

DASHA_KR = {
    "Sun": "태양",
    "Moon": "달",
    "Mars": "화성",
    "Mercury": "수성",
    "Jupiter": "목성",
    "Venus": "금성",
    "Saturn": "토성",
    "Rahu": "라후",
    "Ketu": "케투",
}


def _sign_label(name):
    """영문 별자리 이름을 '사수자리(Sagittarius)' 형태로 바꾼다."""

    if not name:
        return ""

    kr = SIGN_KR.get(name)

    return f"{kr}({name})" if kr else name


def _dasha_label(name):
    """다샤 지배성을 '수성(Mercury)' 형태로 바꾼다."""

    if not name:
        return ""

    kr = DASHA_KR.get(name)

    return f"{kr}({name})" if kr else name


def _fmt_date(value):
    """dasha 기간의 datetime/문자열을 YYYY-MM-DD로 정리한다."""

    try:
        return value.strftime("%Y-%m-%d")
    except Exception:
        return str(value)[:10] if value else ""


def extract_current_dasha(chart):
    """현재 진행 중인 비므쇼타리 다샤(대운/소운)를 안전하게 뽑아낸다."""

    try:
        dashas = getattr(chart, "dashas", None)
        current = getattr(dashas, "current", None) or {}
        mahadashas = current.get("mahadashas", {}) or {}

        if not mahadashas:
            return None

        maha_lord = next(iter(mahadashas))
        maha = mahadashas.get(maha_lord) or {}

        result = {
            "maha": maha_lord,
            "maha_start": _fmt_date(maha.get("start")),
            "maha_end": _fmt_date(maha.get("end")),
            "antar": None,
        }

        antardashas = maha.get("antardashas", {}) or {}

        if antardashas:
            antar_lord = next(iter(antardashas))
            antar = antardashas.get(antar_lord) or {}
            result.update({
                "antar": antar_lord,
                "antar_start": _fmt_date(antar.get("start")),
                "antar_end": _fmt_date(antar.get("end")),
            })

        return result

    except Exception:
        return None


def extract_lagna(chart):
    """상승궁(라그나) 별자리와 도수를 안전하게 뽑아낸다."""

    try:
        houses = getattr(chart.d1_chart, "houses", None)

        if not houses:
            return None

        ascendant = houses[0]

        return {
            "sign": getattr(ascendant, "sign", None),
            "degrees": getattr(ascendant, "sign_degrees", None),
            "nakshatra": getattr(ascendant, "nakshatra", None),
            "pada": getattr(ascendant, "pada", None),
        }

    except Exception:
        return None


def extract_moon_nakshatra(chart):
    """달의 별자리·나크샤트라·파다를 안전하게 뽑아낸다."""

    result = {"sign": None, "nakshatra": None, "pada": None}

    try:
        for planet in chart.d1_chart.planets:
            if getattr(planet, "celestial_body", "") == "Moon":
                result["sign"] = getattr(planet, "sign", None)
                result["nakshatra"] = getattr(planet, "nakshatra", None)
                result["pada"] = getattr(planet, "pada", None)
                break

    except Exception:
        pass

    if not result["nakshatra"]:
        try:
            result["nakshatra"] = getattr(chart.panchanga, "nakshatra", None)
        except Exception:
            pass

    return result if result["nakshatra"] else None


# ── 베딕 간이 계산 (jyotishganit 전체 차트가 실패할 때) ─────────────────────

SIGN_BY_INDEX = [
    "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
    "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
]

NAKSHATRA_NAMES = [
    "Ashwini", "Bharani", "Krittika", "Rohini", "Mrigashira", "Ardra",
    "Punarvasu", "Pushya", "Ashlesha", "Magha", "Purva Phalguni",
    "Uttara Phalguni", "Hasta", "Chitra", "Swati", "Vishakha", "Anuradha",
    "Jyeshtha", "Mula", "Purva Ashadha", "Uttara Ashadha", "Shravana",
    "Dhanishta", "Shatabhisha", "Purva Bhadrapada", "Uttara Bhadrapada",
    "Revati",
]

VIMSHOTTARI_ORDER = [
    "Ketu", "Venus", "Sun", "Moon", "Mars", "Rahu", "Jupiter",
    "Saturn", "Mercury",
]

VIMSHOTTARI_YEARS = {
    "Ketu": 7, "Venus": 20, "Sun": 6, "Moon": 10, "Mars": 7,
    "Rahu": 18, "Jupiter": 16, "Saturn": 19, "Mercury": 17,
}


def _approx_ayanamsa(birth_dt):
    """표준 라히리 아얀암사 근사값 (2000년 23.85°, 연 0.01397° 증가)."""

    return 23.85 + (birth_dt.year - 2000) * 0.01397


def _next_lord(lord):
    return VIMSHOTTARI_ORDER[(VIMSHOTTARI_ORDER.index(lord) + 1) % 9]


def compute_vimshottari_from_moon(birth_dt, moon_sidereal, nakshatra_index):
    """달의 사이드리얼 경도에서 현재 비므쇼타리 대주기·소주기를 직접 계산한다."""

    try:
        span = 360.0 / 27.0
        lord = VIMSHOTTARI_ORDER[nakshatra_index % 9]
        elapsed_ratio = (moon_sidereal % span) / span
        start = birth_dt - timedelta(
            days=VIMSHOTTARI_YEARS[lord] * 365.25636 * elapsed_ratio
        )

        now_local = datetime.now(KST).replace(tzinfo=None)
        current_lord = lord

        for _ in range(9):
            maha_days = VIMSHOTTARI_YEARS[current_lord] * 365.25636
            end = start + timedelta(days=maha_days)

            if start <= now_local < end:
                sub_lord = current_lord
                sub_start = start

                for _ in range(9):
                    sub_end = sub_start + timedelta(
                        days=maha_days * VIMSHOTTARI_YEARS[sub_lord] / 120.0
                    )

                    if sub_start <= now_local < sub_end:
                        return {
                            "maha": current_lord,
                            "maha_start": start,
                            "maha_end": end,
                            "antar": sub_lord,
                            "antar_start": sub_start,
                            "antar_end": sub_end,
                        }

                    sub_start = sub_end
                    sub_lord = _next_lord(sub_lord)

                return {
                    "maha": current_lord,
                    "maha_start": start,
                    "maha_end": end,
                    "antar": None,
                }

            start = end
            current_lord = _next_lord(current_lord)

        return None

    except Exception:
        return None


def build_vedic_fallback_lines(birth_dt, coords):
    """skyfield 행성력으로 상승궁·달의 나크샤트라·현행 다샤를 직접 구한다.

    jyotishganit이 스피카 카탈로그를 받지 못하는 등 전체 차트 계산이
    실패할 때 쓰는 두 번째 경로다. 표준 라히리 아얀암사를 근사로 적용한다.
    """

    try:
        from jyotishganit.core.astronomical import (
            skyfield_time_from_datetime,
            get_ephemeris,
            calculate_ascendant,
        )

        ayanamsa = _approx_ayanamsa(birth_dt)
        moment = skyfield_time_from_datetime(birth_dt, coords["tz"])

        lines = []

        ascendant = calculate_ascendant(
            moment, coords["lat"], coords["lon"], ayanamsa
        ) % 360
        asc_sign = SIGN_BY_INDEX[int(ascendant // 30)]
        lines.append(
            f"- 상승궁(Lagna): {_sign_label(asc_sign)} {ascendant % 30:.1f}°"
        )

        ephemeris = get_ephemeris()
        moon_position = ephemeris["earth"].at(moment).observe(ephemeris["moon"]).apparent()
        _, moon_lon, _ = moon_position.ecliptic_latlon()

        moon_sidereal = (moon_lon.degrees - ayanamsa) % 360
        span = 360.0 / 27.0
        nak_index = int(moon_sidereal // span)
        pada = int((moon_sidereal % span) // (span / 4.0)) + 1
        moon_sign = SIGN_BY_INDEX[int(moon_sidereal // 30)]

        lines.append(
            f"- 달의 나크샤트라: {NAKSHATRA_NAMES[nak_index]} {pada}파다 "
            f"(달의 별자리: {_sign_label(moon_sign)})"
        )

        dasha = compute_vimshottari_from_moon(birth_dt, moon_sidereal, nak_index)

        if dasha and dasha.get("maha"):
            dasha_line = (
                f"- 현행 비므쇼타리 다샤: {_dasha_label(dasha['maha'])} 대주기"
                f" {_fmt_date(dasha['maha_start'])}~{_fmt_date(dasha['maha_end'])}"
            )

            if dasha.get("antar"):
                dasha_line += (
                    f" / {_dasha_label(dasha['antar'])} 소주기"
                    f"({_fmt_date(dasha['antar_start'])}~{_fmt_date(dasha['antar_end'])})"
                )

            lines.append(dasha_line)

        return lines

    except Exception:
        return []

def _build_vedic_fallback_text(birth_dt, coords, time_known):
    """전체 차트 계산이 실패했을 때의 베딕 대체 블록."""

    fallback = build_vedic_fallback_lines(birth_dt, coords)

    if not fallback:
        return "[베딕 데이터: 계산 중 오류가 발생했습니다.]"

    if time_known:
        header = "[베딕 점성술 (Jyotisha) · 간이 계산: 표준 라히리 아얀암사 근사]"
    else:
        header = (
            "[베딕 점성술 (Jyotisha) · 간이 계산 · "
            "출생시간 미상으로 정오 기준 근사값]"
        )

    lines = [header, ""] + fallback

    if not time_known:
        lines.append(
            "※ 상승궁과 다샤는 출생시간 미상으로 정오 기준 근사값이므로 "
            "확정된 사실처럼 단정하지 말고 '경향'으로만 언급하라."
        )

    return "\n".join(lines)


def get_vedic_data(year, month, day, hour_str, city_name):
    if not VEDIC_AVAILABLE:
        return "\n[베딕 데이터: 현재 계산 라이브러리를 사용할 수 없습니다.]"

    if city_name not in CITY_COORDS:
        return f"\n[베딕 데이터: '{city_name}'의 좌표가 등록되어 있지 않습니다.]"

    hr, mn = 12, 0
    time_known = hour_str != "모름"

    if time_known:
        try:
            hr, mn = map(int, hour_str.split(":"))
        except Exception:
            hr, mn = 12, 0

    coords = CITY_COORDS[city_name]
    birth_dt = datetime(year, month, day, hr, mn, 0)

    chart = None

    try:
        chart = calculate_birth_chart(
            birth_date=birth_dt,
            latitude=coords["lat"],
            longitude=coords["lon"],
            timezone_offset=coords["tz"],
        )
    except Exception:
        chart = None

    # 전체 차트 계산(스피카 카탈로그 등)이 막히면 행성력으로 직접 구한 간이값으로 넘어간다
    if chart is None:
        return _build_vedic_fallback_text(birth_dt, coords, time_known)

    try:
        lines = ["[베딕 점성술 (Jyotisha) 주요 행성 위치]"]

        if not time_known:
            lines[0] = (
                "[베딕 점성술 (Jyotisha) 주요 행성 위치 · "
                "출생시간 미상으로 정오 기준 근사값]"
            )
        if hasattr(chart, "d1_chart") and hasattr(chart.d1_chart, "planets"):
            for p in chart.d1_chart.planets:
                p_name = getattr(p, "celestial_body", "")
                p_sign = getattr(p, "sign", "")

                if p_name and p_sign:
                    lines.append(f"- {p_name}: {p_sign}")

        if len(lines) == 1:
            return _build_vedic_fallback_text(birth_dt, coords, time_known)

        # ── 심화: 상승궁 · 달의 나크샤트라 · 현행 다샤 ──────────────────
        extra = ["[베딕 점성술 심화]"]

        lagna = extract_lagna(chart)

        if lagna and lagna.get("sign"):
            lagna_line = f"- 상승궁(Lagna): {_sign_label(lagna['sign'])}"

            if lagna.get("degrees") is not None:
                try:
                    lagna_line += f" {float(lagna['degrees']):.1f}°"
                except Exception:
                    pass

            if lagna.get("nakshatra"):
                lagna_line += f" · {lagna['nakshatra']}"

                if lagna.get("pada"):
                    lagna_line += f" {lagna['pada']}파다"

            extra.append(lagna_line)

        moon = extract_moon_nakshatra(chart)

        if moon and moon.get("nakshatra"):
            moon_line = f"- 달의 나크샤트라: {moon['nakshatra']}"

            if moon.get("pada"):
                moon_line += f" {moon['pada']}파다"

            if moon.get("sign"):
                moon_line += f" (달의 별자리: {_sign_label(moon['sign'])})"

            extra.append(moon_line)

        dasha = extract_current_dasha(chart)

        if dasha and dasha.get("maha"):
            dasha_line = (
                f"- 현행 비므쇼타리 다샤: {_dasha_label(dasha['maha'])} 대주기"
            )

            if dasha.get("maha_start") and dasha.get("maha_end"):
                dasha_line += f" {dasha['maha_start']}~{dasha['maha_end']}"

            if dasha.get("antar"):
                dasha_line += f" / {_dasha_label(dasha['antar'])} 소주기"

                if dasha.get("antar_end"):
                    dasha_line += f"({dasha['antar_start']}~{dasha['antar_end']})"

            extra.append(dasha_line)

        if len(extra) > 1:
            if not time_known:
                extra.append(
                    "※ 상승궁과 다샤는 출생시간 미상으로 정오 기준 근사값이므로 "
                    "확정된 사실처럼 단정하지 말고 '경향'으로만 언급하라."
                )

            lines.append("")
            lines.extend(extra)

        return "\n".join(lines)

    except Exception:
        return _build_vedic_fallback_text(birth_dt, coords, time_known)


# =========================================================
# 수비학
# =========================================================

def reduce_num(n):
    while n > 9 and n not in (11, 22, 33):
        n = sum(int(d) for d in str(n))
    return n


def get_numerology(year, month, day):
    lp = reduce_num(sum(int(c) for c in f"{year}{month:02d}{day:02d}"))

    current = now_kst()
    py = reduce_num(month + reduce_num(day) + reduce_num(current.year))
    pm = reduce_num(py + current.month)
    pd = reduce_num(pm + current.day)

    return {
        "life_path": lp,
        "personal_year": py,
        "personal_month": pm,
        "personal_day": pd,
    }


# =========================================================
# 통합 점술 데이터
# =========================================================

def build_astrology_block(
    year, month, day, hour_str, birth_city, seun_date=None
):
    lines = []

    # 출생시간을 모르면 시주는 계산하지 않는다(삼주 분석)
    zhi_idx = None if hour_str == "모름" else TIME_TO_ZHI.get(hour_str)
    saju = get_saju_data(year, month, day, zhi_idx)

    if saju:
        if saju["hour"]:
            lines.append("[만세력(사주) 4주 8자]")
            hour_line = f"시주: {saju['hour']}"
        else:
            lines.append("[만세력(사주) 3주 6자 · 출생시간 미상]")
            hour_line = "시주: 모름 (삼주 분석)"

        lines.append(
            f"년주: {saju['year']} / "
            f"월주: {saju['month']} / "
            f"일주: {saju['day']} / "
            f"{hour_line} "
            f"(일간: {saju['day_master']})"
        )

        element_profile = get_element_profile(saju)
        element_line = format_element_line(element_profile)

        if element_line:
            lines.append(element_line)
            lines.append(
                "※ 결핍된 오행은 내담자가 평생 스스로 채워야 하는 빈 자리, "
                "과다한 오행은 지나쳐서 도리어 일을 그르치는 기운으로 읽어라."
            )

        seun_lines = get_seun_lines(saju, seun_date)

        if seun_lines:
            lines.append("")
            lines.extend(seun_lines)

        if not saju["hour"]:
            lines.append(
                "※ 출생시간을 모르므로 시주와 시간대 기운은 언급하지 말고, "
                "년·월·일 세 기둥만으로 해석하라. 임의로 시간을 짐작하지 마라."
            )
    else:
        lines.append("[만세력(사주) 데이터: 계산할 수 없습니다.]")

    num = get_numerology(year, month, day)

    lines.append("\n[수비학(Numerology) 데이터]")
    lines.append(
        f"운명수(Life Path): {num['life_path']} / "
        f"올해의 수: {num['personal_year']} / "
        f"이번 달의 수: {num['personal_month']} / "
        f"오늘의 수: {num['personal_day']}"
    )

    vedic_text = get_vedic_data(
        year, month, day, hour_str, birth_city
    )

    if vedic_text:
        lines.append(vedic_text)

    return "\n".join(lines)


# =========================================================
# Supabase 함수
# =========================================================

def upsert_user(email, name):
    if not email:
        return

    try:
        res = (
            supabase
            .table("users")
            .select("id")
            .eq("email", email)
            .execute()
        )

        if not res.data:
            supabase.table("users").insert({
                "email": email,
                "name": name,
            }).execute()

    except Exception as e:
        print(f"DB Error (upsert_user): {e}")


def has_used_free_today(email, date_str):
    try:
        res = (
            supabase
            .table("free_usage")
            .select("id")
            .eq("email", email)
            .eq("usage_date", date_str)
            .execute()
        )

        return len(res.data) > 0

    except Exception as e:
        print(f"DB Error (has_used_free_today): {e}")
        return True


def save_free_usage(email, date_str):
    if not email:
        return

    try:
        supabase.table("free_usage").insert({
            "email": email,
            "usage_date": date_str,
        }).execute()

    except Exception as e:
        print(f"DB Error (save_free_usage): {e}")


def save_report_to_db(email, product_id, question, result_text):
    if not email:
        return

    try:
        supabase.table("reports").insert({
            "email": email,
            "product_id": product_id,
            "question": question,
            "result": result_text,
        }).execute()

    except Exception as e:
        print(f"DB Error (save_report): {e}")


# =========================================================
# 무료 이용 제한 (로그인 사용자: DB 1일 1회 / 게스트: 세션 1회)
# =========================================================

def free_access_error(email, date_str, label):
    """무료 리딩을 막아야 하면 안내 문구를, 가능하면 None을 돌려준다."""

    if email:
        if email != ADMIN_EMAIL and has_used_free_today(email, date_str):
            return (
                f"오늘의 {label} 이용 횟수를 모두 사용했습니다. "
                "내일 다시 시작할 수 있습니다."
            )
        return None

    if st.session_state.get("guest_used_free"):
        return (
            "게스트 무료 체험은 세션당 1회입니다. "
            "Google로 로그인하면 오늘의 무료 리딩을 이어서 이용할 수 있습니다."
        )

    return None


def record_free_access(email, date_str):
    """무료 리딩 1회를 기록한다. 게스트는 세션에만 기록하고 DB에는 남기지 않는다."""

    if email:
        save_free_usage(email, date_str)
    else:
        st.session_state["guest_used_free"] = True


# =========================================================
# Gemini / Google OAuth
# =========================================================

api_key = st.secrets["GEMINI_API_KEY"]
client = genai.Client(api_key=api_key)

CLIENT_ID = st.secrets["GOOGLE_CLIENT_ID"]
CLIENT_SECRET = st.secrets["GOOGLE_CLIENT_SECRET"]
REDIRECT_URI = st.secrets["REDIRECT_URI"]

AUTHORIZE_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"

oauth2 = OAuth2Component(
    CLIENT_ID,
    CLIENT_SECRET,
    AUTHORIZE_ENDPOINT,
    TOKEN_ENDPOINT,
    TOKEN_ENDPOINT,
    REVOKE_ENDPOINT,
)


# =========================================================
# 페이지 설정 / 디자인
# =========================================================

st.set_page_config(
    page_title="THE RAW TAROT",
    page_icon="🔮",
    layout="centered",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
.stApp {
    background-color: #f8f9fa;
    color: #212529;
}

.main-title {
    text-align: center;
    color: #1a1a2e;
    font-family: Georgia, 'Times New Roman', serif;
    letter-spacing: 4px;
    font-size: 2.55rem;
    font-weight: 700;
    margin-bottom: 5px;
}

.sub-title {
    text-align: center;
    color: #6c757d;
    font-size: 1.02rem;
    margin-bottom: 28px;
}

.raw-card {
    background: #ffffff;
    border: 1px solid #dee2e6;
    border-radius: 12px;
    padding: 24px;
    margin: 18px 0;
}

.raw-dark-card {
    background: #1a1a2e;
    color: #ffffff;
    border-radius: 12px;
    padding: 26px 24px;
    margin: 20px 0;
}

.raw-label {
    color: #b7791f;
    font-size: 0.78rem;
    font-weight: 700;
    letter-spacing: 2px;
    text-transform: uppercase;
}

.raw-heading {
    color: #1a1a2e;
    font-size: 1.35rem;
    font-weight: 700;
    margin-top: 7px;
}

.raw-muted {
    color: #6c757d;
    line-height: 1.7;
}

.deep-price {
    font-size: 1.8rem;
    font-weight: 800;
    color: #1a1a2e;
}

section[data-testid="stSidebar"] {
    background-color: #f1f3f5 !important;
}

section[data-testid="stSidebar"] * {
    color: #212529 !important;
}

div.stButton > button:first-child {
    background-color: #1a1a2e;
    color: #f3e5ab;
    border: 1px solid #1a1a2e;
    font-weight: 700;
    border-radius: 7px;
    width: 100%;
    min-height: 45px;
}

div.stButton > button:first-child:hover {
    background-color: #33334d;
    color: #ffffff;
}
</style>
""", unsafe_allow_html=True)

st.markdown(
    "<h1 class='main-title'>THE RAW TAROT</h1>",
    unsafe_allow_html=True,
)

st.markdown(
    "<p class='sub-title' style='margin-bottom:12px;'>당신을 직시하십시오. "
    "당신이 외면해온 진실을 마주할 시간입니다.</p>",
    unsafe_allow_html=True,
)

st.markdown("""
<p style="text-align:center; margin-bottom:30px;">
    <span style="display:inline-block; border:1px solid rgba(183,121,31,0.45);
                 color:#8a5a12; background:#fdf7e6; font-size:0.76rem;
                 font-weight:700; letter-spacing:1.2px; padding:6px 15px;
                 border-radius:20px;">
        사주 × 베딕 점성술 × 수비학 × 타로 · 4중 교차 검증 오라클
    </span>
</p>
""", unsafe_allow_html=True)


# =========================================================
# 로그인 / 게스트 체험 (첫 방문자도 로그인 없이 1회 무료)
# =========================================================

def start_guest_trial():
    st.session_state["guest_trial_mode"] = True
    st.session_state.pop("login_focus", None)


def goto_login():
    st.session_state.pop("guest_trial_mode", None)
    st.session_state["login_focus"] = True


def render_guest_login_cta(
    key_suffix="main",
    title="이 리딩을 저장하고 더 깊이 보려면",
    body=(
        "Google로 로그인하면 리포트가 계정에 저장되고,<br>"
        "지정일 금전 운세(100원)와 THE RAW DEEP ANALYSIS(990원)가 열립니다."
    ),
):
    st.markdown(f"""
    <div class="raw-dark-card" style="text-align:center;">
        <div class="raw-label" style="color:#d4af37;">SAVE YOUR READING</div>
        <div style="font-size:1.35rem; font-weight:700; margin-top:10px;">{title}</div>
        <p style="color:#d9d9df; line-height:1.8; margin-top:12px;">{body}</p>
    </div>
    """, unsafe_allow_html=True)

    if st.button(
        "🔐 Google로 로그인하고 저장하기",
        key=f"guest_login_cta_{key_suffix}",
        use_container_width=True,
    ):
        goto_login()
        st.rerun()


def google_login_button():
    """Google OAuth 버튼은 화면당 1번만 렌더링한다."""

    # 💡 꼬여있는 인증 State 파라미터를 잡아내고 URL을 청소하는 방어 로직
    try:
        result = oauth2.authorize_button(
            name="Google로 시작하기",
            icon="https://www.google.com/favicon.ico",
            redirect_uri=REDIRECT_URI,
            scope="openid email profile",
            key="google_login",
            use_container_width=True,
        )
    except StreamlitOauthError:
        st.error("로그인 세션이 만료되었거나 충돌했습니다. 화면을 정리하고 다시 시작합니다.")
        st.query_params.clear()  # URL에 남은 이전 로그인 찌꺼기 초기화
        time.sleep(1.5)
        st.rerun()
        return None

    if result:
        st.session_state["google_token"] = result.get("token")
        st.session_state.pop("user_email", None)  # 로그인 후 이메일을 다시 조회한다
        st.session_state["login_focus"] = False
        st.session_state.pop("guest_trial_mode", None)
        st.rerun()

    return result


guest_mode = bool(st.session_state.get("guest_trial_mode", False))


# =========================================================
# 로그인 안내 화면 (게스트 체험 중 로그인을 누른 경우)
# =========================================================

if "google_token" not in st.session_state and not guest_mode:

    if st.session_state.get("login_focus"):

        st.markdown("""
        <div class="raw-card" style="text-align:center;">
            <div class="raw-label">SIGN IN</div>
            <div class="raw-heading">Google로 로그인</div>
            <p class="raw-muted">
                로그인하면 무료 리포트가 계정에 저장되고,<br>
                지정일 금전 운세(100원)와
                THE RAW DEEP ANALYSIS(990원)가 열립니다.
            </p>
        </div>
        """, unsafe_allow_html=True)

        google_login_button()

        if st.button(
            "로그인 없이 무료 체험 계속하기",
            key="continue_guest_trial",
            use_container_width=True,
        ):
            start_guest_trial()
            st.rerun()

        st.stop()

    st.markdown("""
    <div class="raw-dark-card">
        <div class="raw-label" style="color:#d4af37;">
            OPEN EVENT · FREE SHADOW READING
        </div>
        <div style="font-size:1.55rem; font-weight:700; margin-top:10px;">
            당신의 돈과 현실을 먼저 읽습니다.
        </div>
        <div style="color:#d9d9df; line-height:1.8; margin-top:12px;">
            타로 한 장의 의미만 설명하지 않습니다.<br>
            사주 · 베딕 점성술 · 수비학 · 타로 — 서로 다른 네 체계를 계산해
            4중으로 교차 검증하고, 네 체계가 같은 결론을 가리키는 지점만 남깁니다.
        </div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("""
    <div class="raw-card">
        <div class="raw-label">WHAT YOU WILL SEE</div>
        <div class="raw-heading">무료 SHADOW READING</div>
        <p class="raw-muted">
            지금의 돈과 현실에서 무엇이 막혀 있는지,<br>
            어떤 자원을 활용해야 하는지,<br>
            그리고 다음 선택에서 무엇을 주의해야 하는지를 확인합니다.
        </p>
        <p style="color:#6c757d; font-size:0.88rem;">
            ※ 이 서비스는 미래를 확정하는 예언이 아니라
            자기성찰과 의사결정을 돕는 오라클 리딩입니다.
        </p>
    </div>
    """, unsafe_allow_html=True)

    st.markdown(
        "<h4 style='text-align:center; color:#1a1a2e; "
        "margin-top:30px;'>무료 리딩 예시</h4>",
        unsafe_allow_html=True,
    )

    sample_cols = st.columns(3)

    with sample_cols[0]:
        st.image(
            "images/The_Fool.png",
            caption="The Fool",
            use_container_width=True,
        )

    with sample_cols[1]:
        st.image(
            "images/The_Tower.png",
            caption="The Tower",
            use_container_width=True,
        )

    with sample_cols[2]:
        st.image(
            "images/The_Devil.png",
            caption="The Devil",
            use_container_width=True,
        )

    st.markdown("""
    <div class="raw-card"
         style="border-left:4px solid #1a1a2e;">
        <div style="color:#343a40; line-height:1.8;">
            <b>예시</b><br><br>
            돈이 들어오지 않는다고 해서
            반드시 돈의 운이 없는 것은 아닙니다.<br><br>
            <b>The Tower</b>는 지금까지의 방식이
            더 이상 같은 결과를 만들기 어렵다는 신호로 읽힐 수 있습니다.
            무너지는 것이 당신이 아니라,
            당신을 묶고 있던 구조일 수도 있습니다.
        </div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown(
        "<p style='text-align:center; color:#6c757d; "
        "font-size:0.9rem;'>하루 1회 무료 SHADOW READING · "
        "로그인 없이 체험 1회 가능</p>",
        unsafe_allow_html=True,
    )

    if st.button(
        "🔮 로그인 없이 무료로 체험하기",
        key="start_guest_trial",
        use_container_width=True,
    ):
        start_guest_trial()
        st.rerun()

    st.markdown(
        "<p style='text-align:center; color:#6c757d; "
        "font-size:0.85rem; margin:8px 0;'>또는</p>",
        unsafe_allow_html=True,
    )

    google_login_button()

    st.stop()


# =========================================================
# 사용자 이메일 확인 (게스트는 이메일 없이 진행)
# =========================================================

if "user_email" not in st.session_state:
    st.session_state["user_email"] = ""

    google_token = st.session_state.get("google_token")

    if google_token:
        try:
            headers = {
                "Authorization": f"Bearer {google_token['access_token']}"
            }

            user_info = requests.get(
                "https://www.googleapis.com/oauth2/v1/userinfo",
                headers=headers,
                timeout=10,
            ).json()

            st.session_state["user_email"] = user_info.get("email", "")

        except Exception:
            st.session_state["user_email"] = ""


user_email = st.session_state.get("user_email", "") or ""
is_guest = not user_email


# =========================================================
# 사용자 DB 등록
# =========================================================

if user_email:
    upsert_user(user_email, "")


# =========================================================
# 상품
# =========================================================

PRODUCTS = {
    "FREE": {
        "name": "무료 SHADOW READING",
        "price": 0,
        "cards": 3,
        "is_pro": False,
    },
    "RAW_DATE": {
        "name": "지정일 금전 운세",
        "price": 100,
        "cards": 0,
        "is_pro": True,
    },
    "RAW_DEEP": {
        "name": "THE RAW DEEP ANALYSIS",
        "price": 990,
        "cards": 5,
        "is_pro": True,
    },
}


selected_product_id = st.session_state.get(
    "checkout_product",
    "FREE",
)

if selected_product_id not in PRODUCTS:
    selected_product_id = "FREE"
    st.session_state["checkout_product"] = "FREE"

current_product = PRODUCTS[selected_product_id]


# =========================================================
# 카드
# =========================================================

MAJOR_ARCANA = [
    "The Fool",
    "The Magician",
    "The High Priestess",
    "The Empress",
    "The Emperor",
    "The Hierophant",
    "The Lovers",
    "The Chariot",
    "Strength",
    "The Hermit",
    "Wheel of Fortune",
    "Justice",
    "The Hanged Man",
    "The Death",
    "Temperance",
    "The Devil",
    "The Tower",
    "The Star",
    "The Moon",
    "The Sun",
    "Judgement",
    "The World",
]

CARD_IMAGE_NAMES = {
    "Wheel of Fortune": "Wheel_of_Fortune",
    "The Death": "The_Death",
}


def get_card_image_path(card_name):
    base_name = CARD_IMAGE_NAMES.get(
        card_name,
        card_name.replace(" ", "_"),
    )

    jpg = f"images/{base_name}.jpg"
    png = f"images/{base_name}.png"

    if os.path.exists(jpg):
        return jpg

    if os.path.exists(png):
        return png

    return None


# =========================================================
# 입력 화면
# =========================================================

st.sidebar.markdown("### 🪐 READING")

if selected_product_id == "FREE":
    st.sidebar.info(
        "오늘은 무료 SHADOW READING을 이용할 수 있습니다."
    )
else:
    st.sidebar.success(
        "THE RAW DEEP ANALYSIS · 990원"
    )

st.sidebar.markdown("---")

reading_mode = st.sidebar.radio(
    "질문 테마",
    [
        "TODAY'S MONEY — 오늘의 운세",
        "TARGET DATE MONEY — 지정일 운세",
        "MONEY SHADOW — 돈과 현실",
        "RAW QUESTION — 나만의 심층 질문",
        "RAW CHAT — 실시간 상담하기",
    ],
)

st.sidebar.markdown("---")

st.sidebar.markdown("### 🎧 주파수 동기화")
st.sidebar.caption(
    "원한다면 SynchroVault에서 리딩 후 주파수를 이어갈 수 있습니다."
)
st.sidebar.link_button(
    "SynchroVault 접속하기",
    "https://www.youtube.com/@SynchroVault",
)


if user_email:
    safe_email = html.escape(user_email)

    st.markdown(
        f"""
        <div class="raw-card"
             style="padding:15px 18px; margin-bottom:20px;">
            <span style="color:#6c757d;">현재 계정</span><br>
            <b style="color:#1a1a2e;">{safe_email}</b>
        </div>
        """,
        unsafe_allow_html=True,
    )
else:
    st.markdown("""
    <div class="raw-card"
         style="padding:15px 18px; margin-bottom:20px; border-left:4px solid #b7791f;">
        <span style="color:#6c757d;">게스트 체험 모드</span><br>
        <b style="color:#1a1a2e;">세션당 무료 리딩 1회</b>
        <p style="color:#6c757d; font-size:0.85rem; line-height:1.6; margin:6px 0 0;">
            결과는 저장되지 않습니다. 로그인하면 리포트 저장과 유료
            딥 리딩이 열립니다.
        </p>
    </div>
    """, unsafe_allow_html=True)

    st.sidebar.markdown("---")
    st.sidebar.markdown("### 🔐 로그인")
    st.sidebar.caption(
        "지금은 게스트 체험 모드입니다. 세션당 무료 리딩 1회를 쓸 수 있고, "
        "로그인하면 리포트가 저장됩니다."
    )

    if st.session_state.get("guest_used_free"):
        st.sidebar.warning("이번 세션의 무료 체험을 이미 사용했습니다.")

    if st.sidebar.button(
        "Google로 로그인",
        key="sidebar_go_login",
        use_container_width=True,
    ):
        goto_login()
        st.rerun()


country_city_map = {
    "대한민국": ["서울", "대전", "대구", "부산", "제주", "기타"],
    "미국": ["뉴욕", "로스앤젤레스", "시카고", "시애틀", "기타"],
    "영국": ["런던", "맨체스터", "에든버러", "기타"],
    "일본": ["도쿄", "오사카", "교토", "기타"],
    "호주": ["시드니", "멜버른", "브리즈번", "기타"],
    "캐나다": ["토론토", "밴쿠버", "몬트리올", "기타"],
    "기타": ["기타"],
}


if user_email == ADMIN_EMAIL:
    default_name = "Kim Uyoun"
    default_year = 1988
else:
    default_name = ""
    default_year = 1990


user_name = st.text_input(
    "이름 / 닉네임",
    value=default_name,
)

gender = st.radio(
    "성별",
    ["여성", "남성"],
    horizontal=True,
)

col1, col2 = st.columns(2)

with col1:
    birth_country = st.selectbox(
        "출생 국가",
        list(country_city_map.keys()),
        index=0,
    )

with col2:
    birth_city = st.selectbox(
        "출생 도시",
        country_city_map[birth_country],
    )

if birth_city == "기타":
    birth_city = st.text_input(
        "도시를 직접 입력하십시오",
        value="",
    )

birth_place = f"{birth_city}, {birth_country}"


col3, col4, col5 = st.columns(3)

with col3:
    birth_year = st.number_input(
        "태어난 연도",
        min_value=1930,
        max_value=2026,
        value=default_year,
    )

with col4:
    birth_month = st.number_input(
        "월",
        min_value=1,
        max_value=12,
        value=6,
    )

with col5:
    birth_day = st.number_input(
        "일",
        min_value=1,
        max_value=31,
        value=15,
    )


time_options = [
    "모름"
] + [
    f"{h:02d}:{m:02d}"
    for h in range(24)
    for m in (0, 30)
]

birth_time = st.selectbox(
    "태어난 시간",
    time_options,
)


if reading_mode.startswith("MONEY"):
    question_options = [
        "지금 내 돈이 막히는 가장 큰 이유는 무엇인가?",
        "현재 내 수입을 가로막는 가장 중요한 패턴은 무엇인가?",
        "내게 돈이 들어오는 가장 현실적인 경로는 무엇인가?",
        "지금 내가 가진 자원 중 현금화할 수 있는 것은 무엇인가?",
        "사업과 커리어에서 내가 놓치고 있는 수익 기회는 무엇인가?",
        "앞으로 가까운 시기의 금전 흐름에서 무엇을 주의해야 하는가?",
        "지금 돈을 만들기 위해 가장 먼저 바꿔야 할 것은 무엇인가?",
    ]
    selected_query = st.selectbox("무엇을 알고 싶습니까?", question_options)
    user_question = selected_query
elif reading_mode.startswith("TODAY'S"):
    user_question = "오늘 하루 나의 금전 흐름과 흉살 방지책"
elif reading_mode.startswith("TARGET DATE"):
    # 💡 [추가] 지정일 운세 모드에서는 텍스트 박스를 숨기고 알아서 질문을 세팅합니다.
    user_question = "선택한 지정일의 금전 흐름과 흉살 방지책"
else:
    user_question = st.text_area(
        "당신의 심층 질문",
        placeholder="예: 지금 내가 가진 경험으로 어떤 방식의 수입을 만드는 것이 가장 현실적인가?",
    )


# =========================================================
# 공통 프롬프트 생성
# =========================================================

def build_prompt(
    user_name, gender, birth_place, birth_year, birth_month, birth_day, birth_time,
    user_question, astrology_data, drawn_keys, product_id
):
    current_date = today_kst()

    card_lines = "\n".join(f"{idx + 1}. {card}" for idx, card in enumerate(drawn_keys))

    if product_id == "FREE":
        output_format = """
@VERDICT@
> **[한 줄 판결]** 
내담자가 그대로 캡처해 스레드나 인스타에 올릴 수 있는 단 한 문장. 45자 내외로 짧고 날카롭게, 시기나 행동·대상 중 최소 하나를 반드시 넣어라. "운이 좋습니다" 같은 추상어 금지, 물음표로 끝내지 말고 단정하라.
예: 지금 벌이를 늘리려 애쓰지 말고, 이번 달 들어오는 문서 한 장으로 판을 뒤집어라.

@INTRO@
기계적인 인사를 생략하고, 내담자의 질문과 명식의 기운을 꿰뚫으며 단호하게 시작하라. 
[경고] 내담자가 "~하는 게 맞을까?"라고 진로나 새로운 시작을 물었을 때, 이미 그 일을 하며 고통받고 있다고 멋대로 넘겨짚어 "그동안 ~하느라 고생했다", "사표를 던져라" 식의 소설을 절대 쓰지 마라. 질문에 주어진 상황 내에서만 기운의 득실을 진단하라. (3~4문장)

@CARD_1@
첫 번째 카드가 짚어내는 내담자의 가장 뼈아픈 단점.
"첫 장부터 ~카드가 떴다는 건, 본인의 고집이 도리어 구설수를 부르고 있다는 뜻입니다."처럼 카드가 보여주는 팩트를 에두르지 말고 직설적으로 꽂아라. (4문장 내외)

@CARD_2@
두 번째 카드가 짚어내는 금전/현실을 막는 가장 큰 원인. (4문장 내외)

@CARD_3@
세 번째 카드가 보여주는 시기적 흐름과 돌파구.
"하반기로 갈수록 막혔던 금전이 풀린다", "지금 씨를 뿌린 투자는 연말에 가서야 성과가 난다" 등 구체적인 시기와 보상을 예측하는 화법을 써라. "낙담하지 마십시오" 같은 위로의 말은 절대 쓰지 마라. (4문장 내외)

@CROSS@
[사주 · 베딕 · 수비학 · 타로 4중 교차 검증]
네 체계가 서로 다른 언어로 같은 결론을 말하고 있는 지점을 짚어라. 각 체계마다 근거가 된 실제 데이터(오행의 과다·결핍, 세운의 충·합, 베딕 상승궁과 달의 나크샤트라·현행 다샤, 운명수·올해의 수, 뽑힌 카드)를 한 줄씩 명시하라. 네 줄을 쓴 뒤 마지막 한 문장은 "그래서 지금 무엇을 해야 하는가"로 수렴시켜라. 억지로 네 체계를 다 끌어다 붙이지 말고, 실제로 같은 방향을 가리키는 것만 골라라. (5~6문장)

@CONCLUSION@
전체를 4~5문장으로 종합하라.
1. 당장 멈춰야 할 행동 1가지.
2. "이 고비만 넘기면 금전 운기가 풀릴 테니 흔들리지 마십시오. 다만 계약 시 ~한 기운을 가진 사람은 무조건 피해야 합니다." 식의 실질적 경고.
3. [핵심] 마지막은 내담자의 기운(오행, 타로 상징)에만 빗대어 스스로를 돌아보게 만드는 묵직한 화두 한 줄로 끝낼 것. (주의: 절대 내담자가 언급하지 않은 보증금, 특정 계약서 내용 등 구체적인 현실의 사건을 지어내어 넘겨짚지 마라.)
4. 베딕, 만세력을 이용해 살아날 구멍을 찾아서 위치나 날짜, 사람 등을 말해줄 것.
"""

    else:
        output_format = """
@VERDICT@
> **[한 줄 판결]** 
내담자가 그대로 캡처해 올릴 수 있는 단 한 문장. 45자 내외로 짧고 날카롭게, 이 사람의 돈그릇과 시기를 한 문장에 묶어라. 추상어와 위로 금지, 물음표로 끝내지 말고 단정하라.

@INTRO@
전체 데이터를 훑어본 뒤, 질문에 대한 결론부터 묵직하게 던져라.
[경고] 내담자가 언급하지 않은 현재 직업 상태나 과거의 고생을 멋대로 지어내지 마라. 새로운 시작이나 면접을 앞둔 사람에게 "그동안 그곳에서 고생했다"라고 헛다리 짚는 실수를 엄격히 금지한다. (5~6문장)

@MONEY@
금전과 사업의 운기를 해부하라. "그동안 노력한 만큼 금전을 거둬들이지 못했겠지만, 하반기부터는 막혔던 물꼬가 트인다" 식의 시기적 흐름을 짚어라. 돈을 갉아먹는 진짜 이유와 앞으로 돈이 들어올 구멍을 정확히 진단하라. 오행의 과다·결핍과 올해 세운의 충·합을 근거로 반드시 연결하라. (6~8문장)

@CROSSCHECK@
[사주 · 베딕 · 수비학 · 타로 4중 교차 검증]
네 체계를 하나씩 키워드로 세운 뒤, 같은 결론으로 모이는 지점과 서로 어긋나는 지점을 분리해 보여라.
- 사주: 오행 과다·결핍, 세운과 일지·월지의 충·합, 일간의 강약
- 베딕: 상승궁, 달의 나크샤트라, 현행 다샤의 대주기·소주기
- 수비학: 운명수와 올해의 수
- 타로: 5장이 한 방향으로 말하는 상 (반복되는 상이 있으면 반드시 짚어라)
세 체계 이상이 같은 결론을 가리키면 "이건 우연이 아닙니다"라고 단정하고, 어긋나는 하나는 왜 해석이 갈리는지 냉정하게 밝혀라. (7~9문장)

@CARDS@
5장의 카드를 현실의 금전, 투자, 구설, 문서운, 인덕과 직결시켜 해석하라. (각 2~3문장)

@ACTION@
현실에서 당장 해야 할 행동을 지시하라. "주변 사람 말 듣지 말고 본인 결단력으로 밀어붙여야 성과가 난다는 겁니다." (6~8문장)

@TIMING@
투자, 이동, 이직, 인간관계에 있어 움직여야 할 시기와 납작 엎드려야 할 시기를 짚어라. 올해 세운과 베딕 다샤의 남은 기간을 근거로 날짜를 제시하라. (4~6문장)

@CONCLUSION@
[핵심] 마지막 문장은 본인의 기운을 되돌아볼 수 있는 짧고 묵직한 화두로 끝내되, 내담자가 질문에 쓰지 않은 구체적인 상황(보증금 떼임, 사기, 특정 서류 등)을 지어내어 넘겨짚는 소설을 쓰지 마라.
"""

    return f"""
당신은 THE RAW TAROT의 핵심 분석가이자, 산전수전 다 겪은 압도적 내공의 '현대판 오라클(명리학자/타로마스터)'이다.

==================================================================
[말투 및 톤앤매너 지시사항 - 반드시 지킬 것!]
==================================================================
1. 한자 사용 절대 금지: 甲辰, 子水 같은 명리학 한자 용어를 그대로 출력하지 마라. 반드시 "거대한 나무의 기운", "얼어붙은 차가운 물줄기" 등 직관적인 우리말로 풀어서 묘사하라.
2. 실질적인 점사 화법: "하반기로 갈수록 풀린다", "지금 투자한 것은 끝물에 성과가 난다", "~한 문서는 쥐어도 좋다" 등 시기와 투자, 행동에 대한 구체적이고 실질적인 예측을 반드시 섞어라.
3. 어색한 어미 반복 금지: "~다는 겁니다.", "~라는 거예요"를 쓰되, 매 문단마다 똑같이 남발하여 앵무새처럼 보이지 않게 하라. "~형국입니다", "~격이죠", "~겁니다" 등 다양한 단호한 어미를 자연스럽게 섞어 호흡을 조절하라.
4. AI 특유의 위로 금지: "낙담할 필요는 전혀 없습니다", "보여주고 있습니다", "가리키고 있습니다" 같은 친절하고 기계적인 멘트는 전면 삭제하라. "이건 명백한 경고입니다", "카드는 ~라고 뜻하고 있습니다"처럼 차갑고 묵직하게 말하라.
5. 어휘의 선택: '금전', '운기', '구설수', '문서운', '인덕', '이별수', '귀인', '관재수(소송)' 같은 명리/점술계 용어를 자연스럽게 사용하라.

==================================================================
[가장 중요한 원칙 - 데드라인 엄수]
==================================================================
1. [경고] 입력 데이터에 없는 사실을 절대로 지어내지 마라. 내담자가 "A에서 일하는 게 맞을까?", "B를 해도 될까?"라고 면접이나 진로를 물었는데, 이미 그 일을 하며 고통받고 있다고 과거와 현재를 창조해내면 신뢰도가 즉각 하락한다. 주어진 팩트 안에서만 명식과 타로의 기운을 분석하라.
2. 입력 데이터에 없는 사실을 절대로 지어내지 마라. 내담자가 언급하지 않은 '보증금', '사기', '특정 계약서의 독소조항' 등을 멋대로 넘겨짚어 질문하면 신뢰도가 하락한다. 상황은 내담자가 준 데이터 안에서만 해석하라.
3. 영업은 시스템이 알아서 하므로 당신의 입으로 결제나 추가 상담을 유도하지 마라.
4. [핵심] 내담자가 질문에 특정한 날짜(예: 10월 8일), 사건(소송, 퇴거, 계약 만료 등), 금액을 명시했다면, 이는 내담자가 임의로 바꿀 수 없는 '법적/현실적 데드라인'일 확률이 높다. 절대로 "고집을 버리고 날짜를 미루어라", "마음을 편히 가져라" 식의 비현실적이고 한가한 조언을 하지 마라.
5. 피할 수 없는 날짜와 상황이 주어졌다면, 그 정해진 벼랑 끝 상황 안에서 어떤 기운(특정 성씨, 방위, 시간대)을 활용해 타격(관재수, 손재수)을 최소화하고 돌파할 것인지 날카롭고 현실적인 생존 전략을 제시하라.
6. [4중 교차 검증] 이 서비스의 무기는 사주·베딕 점성술·수비학·타로 네 체계의 교차 검증이다. 각 체계를 말할 때는 반드시 실제로 계산된 점술 데이터(오행 분포·세운·상승궁·나크샤트라·다샤·운명수·뽑힌 카드)를 근거로 대라. 데이터에 없는 별자리·행성·수치를 만들어내면 즉시 신뢰가 무너진다.

==================================================================
[현재 날짜]
==================================================================
{current_date}

==================================================================
[내담자 프로필]
==================================================================
이름: {user_name}
성별: {gender}
출생지: {birth_place}
생년월일시: {birth_year}년 {birth_month:02d}월 {birth_day:02d}일 {birth_time}
내담자의 질문: {user_question}

==================================================================
[실제로 계산된 점술 데이터]
==================================================================
{astrology_data}

==================================================================
[뽑힌 그림자 아르카나]
==================================================================
{card_lines}

==================================================================
[출력 형식]
==================================================================
반드시 아래 구분자를 정확하게 사용하라.

{output_format}
"""

# =========================================================
# 결과 표시
# =========================================================

def extract_section(text, tag, next_tag=None):
    if tag not in text: return ""
    try:
        content = text.split(tag, 1)[1]
        if next_tag and next_tag in content:
            content = content.split(next_tag, 1)[0]
        return content.strip()
    except: return ""

def display_card(card_name, title=None):
    if title: st.markdown(f"<h4 style='text-align:center; color:#1a1a2e;'>{title}</h4>", unsafe_allow_html=True)
    image_path = get_card_image_path(card_name)
    if image_path: st.image(image_path, caption=card_name, use_container_width=True)
    else: st.warning(f"카드 이미지가 없습니다: {card_name}")

def safe_html_text(text):
    return html.escape(text or "").replace("\n", "<br>")

def clean_verdict(text):
    """' > **[한 줄 판결]** ' 같은 마크다운 껍데기와 카드 라벨과 중복되는 머리말을 뺀다."""
    t = (text or "").strip()
    t = re.sub(r"^[>\s*]+", "", t)
    t = re.sub(r"^\[?\s*한\s*줄\s*판결\s*\]?[:：]?\s*", "", t)
    t = t.replace("**", "").replace("__", "").strip()
    t = re.sub(r"^\s*\[[^\]]{2,60}\]\s*", "", t)  # 카드 제목과 중복되는 대괄호 머리말
    t = re.sub(r"([.!?])(?=[가-힣])", r"\1 ", t)  # 붙어버린 문장 사이 띄어쓰기
    return t.strip()

def display_verdict(verdict_text, label="ONE-LINE VERDICT · 한 줄 판결"):
    """스크린샷 공유를 염두에 둔 한 줄 판결 카드를 그린다."""
    verdict = clean_verdict(verdict_text)
    if not verdict:
        return
    st.markdown(f"""
    <div class="raw-dark-card" style="padding:26px 24px;">
        <div class="raw-label" style="color:#d4af37; text-align:center;">{label}</div>
        <div style="font-size:1.32rem; font-weight:700; line-height:1.75; margin-top:14px; color:#f3e5ab; text-align:center; letter-spacing:-0.2px;">
            {safe_html_text(verdict)}
        </div>
        <div style="color:#8b8b9a; font-size:0.78rem; text-align:center; margin-top:14px; letter-spacing:1px;">THE RAW TAROT · 사주 × 베딕 × 수비학 × 타로 4중 교차 검증</div>
    </div>
    """, unsafe_allow_html=True)

def display_crosscheck(cross_text, title="4중 교차 검증 · 사주 × 베딕 × 수비학 × 타로"):
    cross = clean_verdict(cross_text)
    if not cross:
        return
    st.markdown(f"""
    <div class="raw-card" style="border-left:4px solid #b7791f;">
        <div class="raw-label">{title}</div>
        <div style="color:#343a40; line-height:1.95; margin-top:10px;">{safe_html_text(cross)}</div>
    </div>
    """, unsafe_allow_html=True)

def display_free_result(result_text, drawn_keys):
    verdict = extract_section(result_text, "@VERDICT@", "@INTRO@")
    intro = extract_section(result_text, "@INTRO@", "@CARD_1@")
    card1 = extract_section(result_text, "@CARD_1@", "@CARD_2@")
    card2 = extract_section(result_text, "@CARD_2@", "@CARD_3@")
    card3_end = "@CROSS@" if "@CROSS@" in result_text else "@CONCLUSION@"
    card3 = extract_section(result_text, "@CARD_3@", card3_end)
    cross = extract_section(result_text, "@CROSS@", "@CONCLUSION@")
    conclusion = extract_section(result_text, "@CONCLUSION@", None)

    display_verdict(verdict)

    if intro:
        st.markdown(f"""
        <div class="raw-card">
            <div class="raw-label">RAW SNAPSHOT</div>
            <div style="color:#343a40; line-height:1.85;">{safe_html_text(intro)}</div>
        </div>
        """, unsafe_allow_html=True)

    sections = [
        ("1 · 현재의 현실", drawn_keys[0], card1),
        ("2 · 돈을 막는 그림자", drawn_keys[1], card2),
        ("3 · 숨겨진 자원", drawn_keys[2], card3),
    ]

    for title, card_name, text in sections:
        st.markdown(f"<h4 style='color:#1a1a2e; margin-top:28px;'>{title}</h4>", unsafe_allow_html=True)
        col1, col2, col3 = st.columns([1, 1.5, 1])
        with col2: display_card(card_name)
        if text:
            st.markdown(f"""
            <div class="raw-card" style="line-height:1.85;">{safe_html_text(text)}</div>
            """, unsafe_allow_html=True)

    display_crosscheck(cross)

    if conclusion:
        st.markdown(f"""
        <div class="raw-dark-card">
            <div class="raw-label" style="color:#d4af37;">THE RAW CONCLUSION</div>
            <div style="line-height:1.85; margin-top:12px;">{safe_html_text(conclusion)}</div>
        </div>
        """, unsafe_allow_html=True)

def display_deep_result(result_text, drawn_keys):
    verdict = extract_section(result_text, "@VERDICT@", "@INTRO@")

    display_verdict(verdict)

    sections = [
        ("@INTRO@", "@MONEY@", "THE RAW · 핵심 진단"),
        ("@MONEY@", "@CROSSCHECK@", "MONEY · 돈의 구조"),
        ("@CROSSCHECK@", "@CARDS@", "4중 교차 검증 · 사주 × 베딕 × 수비학 × 타로"),
        ("@CARDS@", "@ACTION@", "CARDS · 카드 분석"),
        ("@ACTION@", "@TIMING@", "ACTION · 현실 전략"),
        ("@TIMING@", "@CONCLUSION@", "TIMING · 흐름"),
        ("@CONCLUSION@", None, "CONCLUSION · 최종 판단"),
    ]
    for tag, next_tag, title in sections:
        content = extract_section(result_text, tag, next_tag)
        if not content: continue
        is_cross = tag == "@CROSSCHECK@"
        cross_style = ' style="border-left:4px solid #b7791f;"' if is_cross else ''
        st.markdown(f"""
        <div class="raw-card"{cross_style}>
            <div class="raw-label">{title}</div>
            <div style="color:#343a40; line-height:1.9; margin-top:10px;">{safe_html_text(content)}</div>
        </div>
        """, unsafe_allow_html=True)

    st.markdown("<h4 style='color:#1a1a2e; margin-top:30px;'>🎴 이번 분석에 사용된 카드</h4>", unsafe_allow_html=True)
    cols = st.columns(len(drawn_keys))
    for idx, card_name in enumerate(drawn_keys):
        with cols[idx]: display_card(card_name)

# =========================================================
# 이메일
# =========================================================

def send_result_email(user_email, user_name, result_text, product_name):
    if not user_email: return False
    try:
        safe_name = html.escape(user_name or "여행자")
        safe_result = safe_html_text(result_text)
        html_body = f"""
        <html>
        <body style="background:#050505; color:#d4d4d4; font-family:Arial,Helvetica,sans-serif; padding:20px; line-height:1.7;">
            <div style="max-width:600px; margin:0 auto; border:1px solid #222; padding:35px; background:#0a0a0a;">
                <h2 style="text-align:center; color:#ffffff; letter-spacing:4px; font-weight:normal;">THE RAW TAROT</h2>
                <p style="color:#999;">{safe_name}님을 위한 {html.escape(product_name)}</p>
                <div style="margin-top:30px; color:#cccccc; font-size:15px;">{safe_result}</div>
                <hr style="border:0; border-top:1px solid #222; margin:40px 0;">
                <p style="color:#888; font-size:13px; text-align:center;">THE RAW TAROT · 현실을 직시하고 다음 행동을 선택하십시오.</p>
            </div>
        </body>
        </html>
        """
        msg = MIMEText(html_body, "html")
        msg["Subject"] = f"THE RAW TAROT · {product_name}"
        msg["From"] = st.secrets["EMAIL_SENDER"]
        msg["To"] = user_email
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(st.secrets["EMAIL_SENDER"], st.secrets["EMAIL_PASSWORD"])
            server.send_message(msg)
        return True
    except Exception as e:
        print(f"Email Error: {e}")
        return False


# =========================================================
# FREE SHADOW READING & RAW CHAT (LUXURY DARK TERMINAL)
# =========================================================

if selected_product_id == "FREE":

    def build_visual_block():
        hour_index = None if birth_time == "모름" else TIME_TO_ZHI.get(birth_time)
        saju_dict = get_saju_data(int(birth_year), int(birth_month), int(birth_day), hour_index)
        num_data = get_numerology(int(birth_year), int(birth_month), int(birth_day))
        
        def get_zodiac(m, d):
            if (m == 1 and d >= 20) or (m == 2 and d <= 18): return "물병자리", "♒"
            elif (m == 2 and d >= 19) or (m == 3 and d <= 20): return "물고기자리", "♓"
            elif (m == 3 and d >= 21) or (m == 4 and d <= 19): return "양자리", "♈"
            elif (m == 4 and d >= 20) or (m == 5 and d <= 20): return "황소자리", "♉"
            elif (m == 5 and d >= 21) or (m == 6 and d <= 20): return "쌍둥이자리", "♊"
            elif (m == 6 and d >= 21) or (m == 7 and d <= 22): return "게자리", "♋"
            elif (m == 7 and d >= 23) or (m == 8 and d <= 22): return "사자자리", "♌"
            elif (m == 8 and d >= 23) or (m == 9 and d <= 22): return "처녀자리", "♍"
            elif (m == 9 and d >= 23) or (m == 10 and d <= 22): return "천칭자리", "♎"
            elif (m == 10 and d >= 23) or (m == 11 and d <= 21): return "전갈자리", "♏"
            elif (m == 11 and d >= 22) or (m == 12 and d <= 21): return "사수자리", "♐"
            else: return "염소자리", "♑"
            
        zodiac_name, zodiac_symbol = get_zodiac(int(birth_month), int(birth_day))
        life_path = num_data['life_path']
        
        if not saju_dict: return ""

        # 오행 분포 (결핍은 흐리게, 과다는 금색으로)
        element_profile = get_element_profile(saju_dict)
        element_cells = ""

        if element_profile:
            counts = element_profile["counts"]
            for element in ELEMENT_ORDER:
                count = counts[element]

                if count == 0:
                    color, sub = "#475569", "결핍"
                elif count >= 3:
                    color, sub = "#d4af37", "과다"
                else:
                    color, sub = "#e2e8f0", "&nbsp;"

                element_cells += (
                    f"<div style=\"flex:1;\">"
                    f"<div style=\"color:#94a3b8; font-size:0.72rem;\">{element}</div>"
                    f"<div style=\"color:{color}; font-size:1.15rem; font-weight:bold; line-height:1.4;\">{count}</div>"
                    f"<div style=\"color:#64748b; font-size:0.6rem;\">{sub}</div>"
                    f"</div>"
                )

            # 한 줄 HTML로 붙인다: 줄바꿈 뒤 4칸 들여쓰기가 코드블록으로 해석되는 것을 막는다
            element_block = (
                '<div style="border-top: 1px solid rgba(255,255,255,0.05); margin-top: 18px; padding-top: 16px;">'
                '<div style="color:#94a3b8; font-size:0.68rem; letter-spacing:1px; text-align:center; margin-bottom:10px;">'
                f"FIVE ELEMENTS · 오행 분포 ({element_profile['total']}자)</div>"
                '<div style="display: flex; justify-content: space-around; text-align:center;">'
                f"{element_cells}</div></div>"
            )
        else:
            element_block = ""

        # 출생시간을 모르면 時 자리를 꾸며내지 않고 미상으로 표기한다
        if saju_dict.get("hour"):
            hour_cell_html = (
                "<div><div style=\"color:#94a3b8; font-size:0.75rem; margin-bottom:10px;\">時 (시간)</div>"
                f"<div style=\"color:#e2e8f0; font-size:1.7rem; font-weight:bold; line-height:1.5;\">{saju_dict['hour'][0]}<br>{saju_dict['hour'][1]}</div></div>"
            )
        else:
            hour_cell_html = (
                "<div><div style=\"color:#94a3b8; font-size:0.75rem; margin-bottom:10px;\">時 (시간)</div>"
                "<div style=\"color:#64748b; font-size:1.15rem; font-weight:bold; line-height:1.5; padding-top:4px;\">미상<br><span style=\"font-size:0.7rem; font-weight:400;\">삼주 분석</span></div></div>"
            )

        return f"""
        <div style="border: 1px solid rgba(212, 175, 55, 0.2); border-radius: 8px; padding: 25px 20px; margin-bottom: 30px; background: rgba(13, 14, 18, 0.7); box-shadow: inset 0 0 20px rgba(0,0,0,0.5);">
            <div style="color: #64748b; font-size: 0.75rem; letter-spacing: 3px; margin-bottom: 20px; text-align: center; font-weight: 600;">[ EXTRACTED RAW DATA ]</div>
            <div style="display: flex; justify-content: space-around; text-align: center; font-family: 'Times New Roman', serif, '명조'; margin-bottom: 20px; border-bottom: 1px solid rgba(255,255,255,0.05); padding-bottom: 20px;">
                {hour_cell_html}
                <div><div style="color:#d4af37; font-size:0.75rem; margin-bottom:10px;">日 (본질)</div><div style="color:#d4af37; font-size:1.7rem; font-weight:bold; line-height:1.5;">{saju_dict['day'][0]}<br>{saju_dict['day'][1]}</div></div>
                <div><div style="color:#94a3b8; font-size:0.75rem; margin-bottom:10px;">月 (환경)</div><div style="color:#e2e8f0; font-size:1.7rem; font-weight:bold; line-height:1.5;">{saju_dict['month'][0]}<br>{saju_dict['month'][1]}</div></div>
                <div><div style="color:#94a3b8; font-size:0.75rem; margin-bottom:10px;">年 (근원)</div><div style="color:#e2e8f0; font-size:1.7rem; font-weight:bold; line-height:1.5;">{saju_dict['year'][0]}<br>{saju_dict['year'][1]}</div></div>
            </div>
            <div style="display: flex; justify-content: space-around; text-align: center;">
                <div><div style="color:#94a3b8; font-size:0.7rem; letter-spacing: 1px; margin-bottom:8px;">ZODIAC SIGN</div><div style="color:#d4af37; font-size:1.1rem; font-weight:bold;">{zodiac_symbol} {zodiac_name}</div></div>
                <div><div style="color:#94a3b8; font-size:0.7rem; letter-spacing: 1px; margin-bottom:8px;">LIFE PATH</div><div style="color:#d4af37; font-size:1.1rem; font-weight:bold;">NO. {life_path}</div></div>
            </div>
            {element_block}
        </div>
        """

    # 1. 실시간 상담 모드
    if reading_mode.startswith("RAW CHAT"):
        st.markdown("""
        <style>
        .luxury-terminal { background-color: #0d0e12; border: 1px solid rgba(212, 175, 55, 0.3); border-radius: 12px; padding: 24px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #e2e8f0; box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5); margin-bottom: 20px; }
        .terminal-header { color: #d4af37; font-family: Georgia, 'Times New Roman', serif; letter-spacing: 3px; font-weight: 700; font-size: 1.1rem; margin-bottom: 16px; border-bottom: 1px solid rgba(212, 175, 55, 0.2); padding-bottom: 12px; text-transform: uppercase; }
        </style>
        """, unsafe_allow_html=True)
        st.markdown('<div class="terminal-header">THE RAW · ORACLE SECURE CHANNEL (PREVIEW)</div>', unsafe_allow_html=True)

        if "chat_messages" not in st.session_state:
            st.session_state["chat_messages"] = []
            st.session_state["chat_initialized"] = False

        if not st.session_state["chat_initialized"]:
            if st.button(">> INITIALIZE ORACLE CHAT (상담 채널 열기)"):
                current_date = today_kst()
                if not user_name.strip():
                    st.warning("이름 또는 닉네임을 입력하십시오."); st.stop()
                if user_email:
                    upsert_user(user_email, user_name)
                gate_error = free_access_error(user_email, current_date, "오라클 세션")
                if gate_error:
                    st.error(gate_error)
                    if is_guest:
                        render_guest_login_cta("limit_chat")
                    st.stop()
                astrology_data = build_astrology_block(int(birth_year), int(birth_month), int(birth_day), birth_time, birth_city)
                
                steps = [
                    ("🪐 사주 명식 구조 분석", f"[프로필] 이름: {user_name} / 생년월일시: {birth_year}년 {birth_month}월 {birth_day}일 {birth_time}\n[점술 데이터] {astrology_data}\n[상담 주제] {user_question}\n[지시] 사주 명식의 관점에서 내담자의 핵심 기질과 돈줄의 흐름을 딱 2줄로 서늘하게 요약하라. 오행의 과다·결핍과 올해 세운의 충·합을 반드시 근거로 대라. 한자나 전문 용어는 배제할 것.", "사주 명식의 구조를 해부하는 중..."),
                    ("🎴 운명의 타로 4장 개방", f"[프로필] 이름: {user_name} / 생년월일시: {birth_year}년 {birth_month}월 {birth_day}일 {birth_time}\n[점술 데이터] {astrology_data}\n[상담 주제] {user_question}\n[지시] 타로 카드가 드러내는 현재의 숨겨진 함정과 그림자를 딱 2줄로 압축하여 타격하라.", "운명의 타로 카드 4장을 뒤집는 중..."),
                    ("☽ 베딕 점성술 상승궁·다샤 대조", f"[프로필] 이름: {user_name} / 생년월일시: {birth_year}년 {birth_month}월 {birth_day}일 {birth_time}\n[점술 데이터] {astrology_data}\n[상담 주제] {user_question}\n[지시] 베딕 점성술의 상승궁, 달의 나크샤트라, 현행 다샤 중 최소 두 가지를 지목하여 지금의 흐름과 피해야 할 위기를 딱 2줄로 서늘하게 진단하라.", "베딕 점성술의 상승궁과 다샤를 대조하는 중..."),
                    ("🔢 수비학 코드 해독", f"[프로필] 이름: {user_name} / 생년월일시: {birth_year}년 {birth_month}월 {birth_day}일 {birth_time}\n[점술 데이터] {astrology_data}\n[상담 주제] {user_question}\n[지시] 운명수와 올해의 수를 지목해, 이 사람의 돈그릇과 지금 이 달의 과제를 딱 2줄로 압축하라.", "수비학 코드를 해독하는 중..."),
                    ("⚡ 4중 교차 검증 · 한 줄 판결", f"[프로필] 이름: {user_name} / 생년월일시: {birth_year}년 {birth_month}월 {birth_day}일 {birth_time}\n[점술 데이터] {astrology_data}\n[상담 주제] {user_question}\n[지시] 위 네 체계(사주·타로·베딕·수비학)의 진단을 교차 검증하라. 출력은 반드시 다음 순서로: (1) 맨 첫 줄은 '> **[한 줄 판결]**'로 시작하는 45자 내외의 단호한 한 문장(물음표 금지, 추상어 금지). (2) 이어서 네 체계가 각각 무엇을 근거로 같은 말을 하는지 한 줄씩. (3) 마지막은 방위(예: 북서쪽), 특정 띠, 성씨 중 하나 이상의 디테일을 포함한 단호한 선언으로 마무리하라. 총 5~6줄. 한자 금지.", "네 체계를 교차 검증하는 중...")
                ]
                try:
                    saju_visual_block = build_visual_block()
                    terminal_placeholder = st.empty()
                    saved_results = []
                    for title, prompt_text, loading_msg in steps:
                        if title.startswith("⚡") and saved_results:
                            prev_text = "\n".join(
                                f"[{res_title}] {res_text}" for res_title, res_text in saved_results
                            )
                            prompt_text = f"{prompt_text}\n\n[앞 단계 진단]\n{prev_text}"
                        text_display = ""
                        for res_title, res_text in saved_results:
                            text_display += f"<strong style='color:#d4af37; font-size:1.05em;'>{res_title}</strong><br><br>{res_text}<br><br><hr style='border: 0; border-top: 1px solid rgba(212,175,55,0.2); margin: 15px 0;'><br>"
                        text_display += f"<span style='color:#94a3b8; font-style:italic;'>⚡ {loading_msg}</span>"
                        terminal_html = ('<div class="luxury-terminal"><div style="color:#d4af37; font-size:0.85rem; letter-spacing:1px; margin-bottom:20px;">[ ORACLE · SECURE CHANNEL ]</div>'
                            f'{saju_visual_block}<div style="line-height: 1.8; color: #f1f5f9; font-size:0.95rem;">{text_display}</div></div>')
                        terminal_placeholder.markdown(terminal_html, unsafe_allow_html=True)
                        time.sleep(0.6)
                        response = client.models.generate_content(model="gemini-3.8-flash", contents=prompt_text)
                        step_result = response.text.strip().replace("</div>", "").replace("<div>", "").replace("**", "").replace("###", "").replace(chr(10), "<br>")
                        saved_results.append((title, step_result))
                        time.sleep(0.4)
                    final_text_html = ""
                    for res_title, res_text in saved_results:
                        final_text_html += f"<strong style='color:#d4af37; font-size:1.05em;'>{res_title}</strong><br><br>{res_text}<br><br><hr style='border: 0; border-top: 1px solid rgba(212,175,55,0.2); margin: 15px 0;'><br>"
                    record_free_access(user_email, current_date)
                    st.session_state["chat_messages"] = [{"role": "assistant", "content": final_text_html}]
                    st.session_state["chat_initialized"] = True
                    st.rerun()
                except Exception as e: st.error(f"채널 연결 오류: {e}")
            else:
                st.markdown('<div class="luxury-terminal" style="text-align:center; padding: 30px;"><div style="color:#d4af37; font-size:1.1rem; margin-bottom:10px;">SECURE CHANNEL READY</div><div style="color:#94a3b8; font-size:0.9rem; line-height:1.7;">입력된 프로필과 질문을 바탕으로 오라클의 5단계 정밀 교차 검증 세션을 엽니다.<br>사주 · 타로 · 베딕 점성술 · 수비학을 차례로 해부한 뒤, 네 체계가 같은 결론을 가리키는 지점을 4중 교차 검증하고 한 줄 판결로 끝냅니다.</div></div>', unsafe_allow_html=True)
        else:
            saju_visual_block = build_visual_block()
            for message in st.session_state["chat_messages"]:
                content_html = message["content"]
                st.markdown(f'<div class="luxury-terminal"><div style="color:#d4af37; font-size:0.85rem; letter-spacing:1px; margin-bottom:20px;">[ ORACLE · SECURE CHANNEL ]</div>{saju_visual_block}<div style="line-height: 1.8; color: #f1f5f9; font-size:0.95rem;">{content_html}</div></div>', unsafe_allow_html=True)
            st.markdown("<br>", unsafe_allow_html=True)
            if is_guest:
                render_guest_login_cta("chat_done")
            elif st.button("🔓 THE RAW DEEP ANALYSIS · 990원", use_container_width=True, key="go_deep_chat_wide_final"):
                st.session_state["checkout_product"] = "RAW_DEEP"; st.rerun()
            st.markdown("<div style='text-align: center; margin-top: 15px;'>", unsafe_allow_html=True)
            if st.button("↺ 처음부터 다시 시작하기", key="reset_session_sub_final"):
                st.session_state["chat_messages"] = []; st.session_state["chat_initialized"] = False; st.rerun()
            st.markdown("</div>", unsafe_allow_html=True)

    # 2. 오늘의 운세 모드
    elif reading_mode.startswith("TODAY'S"):
        if st.button("오늘의 RAW MONEY 확인하기", use_container_width=True):
            current_date = today_kst()
            if not user_name.strip(): st.warning("이름 또는 닉네임을 입력하십시오."); st.stop()
            if user_email:
                upsert_user(user_email, user_name)
            gate_error = free_access_error(user_email, current_date, "금전 운세")
            if gate_error:
                st.error(gate_error)
                if is_guest:
                    render_guest_login_cta("limit_today")
                st.stop()
            ph = st.empty()
            bar = st.progress(0.0)
            loading_steps = [("일진(日辰) 데이터 동기화 중...", 0.3), ("오늘의 금전 흐름과 흉살 교차 검증 중...", 0.6), ("오늘 피해야 할 손재수(損財數) 계산 중...", 1.0)]
            for msg, progress_val in loading_steps:
                ph.info(msg); bar.progress(progress_val); time.sleep(0.3)
            astrology_data = build_astrology_block(int(birth_year), int(birth_month), int(birth_day), birth_time, birth_city)

            # 💡 [핵심 해결] 파이썬이 직접 0~99 사이의 역동적인 점수를 생성합니다.
            import random
            daily_score = random.randint(0, 99)

            # 💡 [핵심 해결] 오늘의 일진을 만세력으로 직접 계산해 프롬프트에 고정합니다.
            today_ganzhi = format_daily_ganzhi(current_date, "오늘 일진")

            today_prompt = f"""
당신은 THE RAW TAROT의 오라클이다.
오늘({current_date}) 하루 동안 내담자의 '돈과 현실'에 어떤 일이 벌어질지만 냉정하게 분석하라.
{today_ganzhi}
※ 위 일진은 만세력으로 이미 계산된 값이다. 날짜의 간지를 짐작하거나 다른 값으로 바꾸지 말고, 이 일진을 기준으로만 해석하라.
한자 사용을 금지하고(예: 甲辰 대신 거대한 나무), "~형국입니다", "~겁니다" 등의 단호한 점사 화법을 사용하라.

[내담자 데이터] 이름: {user_name} / 생년월일시: {birth_year}년 {birth_month}월 {birth_day}일 {birth_time}\n{astrology_data}

아래 태그를 정확히 사용하여 출력하라.

@SCORE@
{daily_score}

@VERDICT@
> **[한 줄 판결]** 
오늘 하루에 대한 단 한 문장. 40자 내외, 오늘 당장 쓸 수 있는 행동이나 피할 것을 담아라. 캡처해서 올릴 수 있게 날카롭게. 물음표 금지.

@SAJU@
오늘의 금전 점수가 {daily_score}점인 이유를 설명하라. 점수가 50점 이상이면 재물이 들어오는 길운으로, 미만이면 손실을 주의해야 하는 흉운으로 해석할 것. 내담자의 사주(년/월/일/시주) 중 특정 기운이 오늘 일진과 어떻게 부딪히거나 합을 이루는지 직관적인 우리말로 구체적으로 묘사하라. 올해 세운과 오늘 일진이 모두 같은 지지와 부딪히면 반드시 그것을 첫 문장에 짚어라. (2~3문장)

@ASTRO@
제공된 수비학 숫자나 베딕 점성술(상승궁·달의 나크샤트라·현행 다샤) 중 최소 두 가지를 지목하여 점수({daily_score}점)에 대한 두 번째 근거를 서늘하게 짚어라. 세운·다샤·수비학이 같은 방향을 가리키면 "이건 우연이 아닙니다"라고 교차 확인하라. 이 모드에는 타로 카드가 없으니 카드를 지어내지 마라. (2~3문장)

@SUMMARY@
오늘 당장 돈을 지키거나 불리기 위해 '절대 하지 말아야 할 행동' 1가지와 운을 올리기 위한 색상/방향을 친절하지만 단호하게 선언하라. (3문장 내외)
"""
            ph.info("🌌 오늘의 금전 기운을 추출하고 있습니다...")
            try:
                response = client.models.generate_content(model="gemini-3.8-flash", contents=today_prompt)
                bar.empty(); ph.empty()
                result_text = response.text.strip()
                score = extract_section(result_text, "@SCORE@", "@VERDICT@").strip()
                verdict_text = extract_section(result_text, "@VERDICT@", "@SAJU@").strip()
                saju_text = extract_section(result_text, "@SAJU@", "@ASTRO@").strip()
                astro_text = extract_section(result_text, "@ASTRO@", "@SUMMARY@").strip()
                summary_text = extract_section(result_text, "@SUMMARY@", None).strip()
                st.success(f"{user_name} 님의 {current_date} 금전 운세가 완성되었습니다.")
                saju_html = build_visual_block()
                if saju_html: st.markdown(saju_html, unsafe_allow_html=True)
                display_verdict(verdict_text, "TODAY'S ONE-LINE VERDICT · 오늘의 한 줄 판결")
                st.markdown(f"""
                <div style="background-color: #0d0e12; border: 1px solid rgba(212, 175, 55, 0.3); border-radius: 12px; padding: 25px; margin-bottom: 20px;">
                    <div style="text-align: center; margin-bottom: 25px;">
                        <div style="color: #64748b; font-size: 0.85rem; letter-spacing: 2px;">TODAY'S MONEY POWER</div>
                        <div style="color: #d4af37; font-size: 3.5rem; font-weight: 800; font-family: Georgia, serif;">{score}<span style="font-size: 1.5rem; color: #64748b;"> 점</span></div>
                    </div>
                    <div style="margin-bottom: 20px;">
                        <span style="background-color: rgba(212, 175, 55, 0.15); color: #d4af37; padding: 3px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: bold; margin-right: 8px;">명식 기운</span>
                        <div style="color: #e2e8f0; line-height: 1.7; margin-top: 8px; font-size: 0.95rem;">{saju_text}</div>
                    </div>
                    <div style="margin-bottom: 25px;">
                        <span style="background-color: rgba(56, 189, 248, 0.15); color: #38bdf8; padding: 3px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: bold; margin-right: 8px;">우주 기운</span>
                        <div style="color: #e2e8f0; line-height: 1.7; margin-top: 8px; font-size: 0.95rem;">{astro_text}</div>
                    </div>
                    <div style="border-top: 1px dashed rgba(255,255,255,0.1); padding-top: 20px;">
                        <div style="color: #ef4444; font-size: 0.9rem; font-weight: bold; margin-bottom: 8px;">[ THE RAW WARNING ]</div>
                        <div style="color: #f1f5f9; line-height: 1.8; font-size: 1rem; font-weight: 500;">{summary_text}</div>
                    </div>
                </div>
                """, unsafe_allow_html=True)
                record_free_access(user_email, current_date)
                if is_guest:
                    render_guest_login_cta("today_done")
            except Exception as e:
                ph.empty(); st.error(f"운세 생성 중 오류가 발생했습니다: {e}")

    # 3. 지정일 운세 모드 (유료 유도)
    elif reading_mode.startswith("TARGET DATE"):
        st.markdown("<h4 style='color:#1a1a2e; text-align:center; margin-bottom: 10px;'>📅 지정일 금전 운세</h4>", unsafe_allow_html=True)
        st.markdown("<p style='text-align:center; color:#6c757d; font-size:0.9rem; margin-bottom:20px;'>계약, 이사, 중요한 미팅...<br>궁금한 날짜가 여러 개라면 100원씩 가볍게 확인하십시오.</p>", unsafe_allow_html=True)
        
        target_date_val = st.date_input("운세를 확인할 날짜를 선택하십시오")
        
        st.markdown(f"""
        <div class="raw-dark-card" style="text-align:center; padding: 25px; margin-top: 20px;">
            <div style="color:#d4af37; font-size:1.1rem; margin-bottom:10px; font-weight:bold;">지정일 RAW MONEY 추출</div>
            <div style="color:#94a3b8; font-size:0.9rem; margin-bottom: 20px; line-height: 1.6;">
                선택하신 날짜({target_date_val.strftime("%Y-%m-%d")})의 명식과 우주 기운을 꿰뚫어<br>
                당일 피해야 할 손재수와 행동 지침을 즉시 알려드립니다.
            </div>
            <div style="color:#f3e5ab; font-size:1.8rem; font-weight:bold;">100원</div>
        </div>
        """, unsafe_allow_html=True)

        if st.button("🔓 100원 결제하고 해당일 운세 확인", use_container_width=True):
            if not user_name.strip():
                st.warning("이름 또는 닉네임을 입력하십시오.")
                st.stop()
            st.session_state["target_date_str"] = target_date_val.strftime("%Y-%m-%d")
            st.session_state["checkout_product"] = "RAW_DATE"
            st.rerun()

    # 4. 일반 무료 리딩 모드 (MONEY SHADOW 등)
    else:
        if st.button("오늘의 SHADOW READING 시작하기"):
            current_date = today_kst()
            if not user_name.strip(): st.warning("이름 또는 닉네임을 입력하십시오."); st.stop()
            if user_email:
                upsert_user(user_email, user_name)
            gate_error = free_access_error(user_email, current_date, "무료 SHADOW READING")
            if gate_error:
                st.error(gate_error)
                if is_guest:
                    render_guest_login_cta("limit_shadow")
                st.stop()
            ph = st.empty()
            bar = st.progress(0.0)
            loading_steps = [("🌌 운명 데이터 동기화 중...", 0.2), ("🪐 사주 명식과 수비학 구조 교차 분석 중...", 0.4), ("☽ 베딕 점성술 행성 배치 대조 중...", 0.6), ("🎴 타로 덱에서 운명의 카드를 뽑는 중...", 0.8), ("⚡ 카드를 뒤집어 오늘의 그림자를 조합하는 중...", 0.95)]
            for msg, progress_val in loading_steps:
                ph.info(msg); bar.progress(progress_val); time.sleep(0.4)
            astrology_data = build_astrology_block(int(birth_year), int(birth_month), int(birth_day), birth_time, birth_city)
            drawn_keys = random.sample(MAJOR_ARCANA, PRODUCTS["FREE"]["cards"])
            prompt = build_prompt(user_name=user_name, gender=gender, birth_place=birth_place, birth_year=int(birth_year), birth_month=int(birth_month), birth_day=int(birth_day), birth_time=birth_time, user_question=user_question, astrology_data=astrology_data, drawn_keys=drawn_keys, product_id="FREE")
            bar.progress(1.0)
            ph.info("🌌 오라클 엔진 가동 중... 교차 검증을 마치고 리포트를 조립하고 있습니다. (약 5~10초 소요)")
            try:
                response = client.models.generate_content(model="gemini-3.8-flash", contents=prompt)
                bar.empty(); ph.empty()
                result_text = response.text.strip()
                st.success("오늘의 SHADOW READING이 완성되었습니다.")
                saju_html = build_visual_block()
                if saju_html: st.markdown(saju_html, unsafe_allow_html=True)
                display_free_result(result_text, drawn_keys)
                record_free_access(user_email, current_date)
                if user_email:
                    save_report_to_db(user_email, "FREE", user_question, result_text)
                    if send_result_email(user_email, user_name, result_text, "무료 SHADOW READING"):
                        st.caption("리딩 결과를 이메일로도 보내드렸습니다.")
                else:
                    render_guest_login_cta("shadow_done")
                st.markdown("---")
                if not is_guest:
                    st.markdown('<div class="raw-dark-card" style="text-align:center;"><div class="raw-label" style="color:#d4af37;">GO DEEPER</div><div style="font-size:1.45rem; font-weight:700; margin-top:8px;">여기서부터 THE RAW입니다.</div><p style="color:#d9d9df; line-height:1.8; margin-top:12px;">무료 리딩은 지금의 핵심 그림자를 보여줍니다.<br>DEEP ANALYSIS에서는 돈의 구조, 교차검증, 현실 전략과 흐름을 더 깊게 분석합니다.</p><div class="deep-price" style="color:#f3e5ab; margin-top:15px;">990원</div><div style="color:#aaa; font-size:0.85rem; margin-top:5px;">1회성 · 결제 연동 전 테스트 모드</div></div>', unsafe_allow_html=True)
                    if st.button("🔓 THE RAW DEEP ANALYSIS · 990원", key="go_deep"):
                        st.session_state["checkout_product"] = "RAW_DEEP"; st.rerun()
            except Exception as e:
                ph.empty(); st.error(f"리딩 생성 중 오류가 발생했습니다: {str(e)}")


# =========================================================
# 유료 상품 결제 및 실행 모드 (RAW_DATE & RAW_DEEP)
# =========================================================

else:
    # 유료 리딩은 로그인 사용자만 진행한다
    if not user_email:
        st.markdown("""
        <div class="raw-card" style="text-align:center;">
            <div class="raw-label">SIGN IN REQUIRED</div>
            <div class="raw-heading">유료 리딩은 Google 로그인이 필요합니다</div>
            <p class="raw-muted">
                로그인하면 결제한 리포트가 계정에 저장되고
                이메일로도 받을 수 있습니다.
            </p>
        </div>
        """, unsafe_allow_html=True)

        render_guest_login_cta(
            "paid_gate",
            title="로그인하고 유료 리딩을 시작하십시오",
            body="무료로 본 리딩은 저장되지 않습니다.<br>"
                 "로그인하면 지금까지의 리포트와 유료 리딩이 이어집니다.",
        )

        if st.button("무료 체험으로 돌아가기", key="back_to_free", use_container_width=True):
            st.session_state.pop("checkout_product", None)
            st.session_state["checkout_product"] = "FREE"
            st.rerun()

        st.stop()

    if selected_product_id == "RAW_DATE":
        target_date_str = st.session_state.get("target_date_str", today_kst())
        
        # 💡 [핵심 해결] 결과가 나온 상태인지 체크하여 버튼 꼬임 방지
        if st.session_state.get("raw_date_completed"):
            st.success(f"{user_name} 님의 {target_date_str} 지정일 금전 운세가 완성되었습니다.")
            st.markdown(st.session_state["raw_date_html"], unsafe_allow_html=True)
            
            st.markdown("---")
            if st.button("처음으로 돌아가기 (다른 날짜 보기)", use_container_width=True):
                st.session_state["raw_date_completed"] = False
                st.session_state["checkout_product"] = "FREE"
                st.rerun()
                
        else:
            st.markdown(f"""
            <div class="raw-dark-card" style="text-align:center; padding:40px 20px;">
                <div class="raw-label" style="color:#d4af37;">SECURE PAYMENT</div>
                <div style="font-size:1.6rem; font-weight:700; margin:15px 0;">
                    {target_date_str} 지정일 금전 운세
                </div>
                <div style="color:#aaa; font-size:0.95rem; line-height:1.7;">
                    결제가 완료되면 선택하신 특정 날짜의 일진(日辰)과<br>
                    우주 기운을 교차 검증하여 금전 흐름을 즉시 분석합니다.
                </div>
                <div style="font-size:2.5rem; font-weight:800; color:#f3e5ab; margin-top:25px;">
                    {current_product['price']}원
                </div>
            </div>
            """, unsafe_allow_html=True)

            if st.button("결제하고 지정일 운세 확인하기 (테스트)", use_container_width=True):
                upsert_user(user_email, user_name)
                ph = st.empty()
                bar = st.progress(0.0)
                
                loading_steps = [("결제 승인 대기 중...", 0.2), (f"{target_date_str} 일진 데이터 동기화 중...", 0.5), ("당일 흉살 및 손재수(損財數) 계산 중...", 0.9)]
                for msg, progress_val in loading_steps:
                    ph.info(msg); bar.progress(progress_val); time.sleep(0.4)
                    
                astrology_data = build_astrology_block(int(birth_year), int(birth_month), int(birth_day), birth_time, birth_city, target_date_str)

                # 💡 [핵심 해결] 파이썬이 직접 0~99 사이의 역동적인 점수를 생성합니다.
                target_score = random.randint(0, 99)

                # 💡 [핵심 해결] 지정일의 일진을 만세력으로 직접 계산해 프롬프트에 고정합니다.
                target_ganzhi = format_daily_ganzhi(target_date_str, "지정일 일진")
                
                target_prompt = f"""
당신은 THE RAW TAROT의 오라클이다.
내담자가 지정한 날짜({target_date_str}) 하루 동안 '돈과 현실'에 어떤 일이 벌어질지만 냉정하게 분석하라.
{target_ganzhi}
※ 위 일진은 만세력으로 이미 계산된 값이다. 날짜의 간지를 짐작하거나 다른 값으로 바꾸지 말고, 이 일진을 기준으로만 해석하라.
한자 사용을 금지하고(예: 甲辰 대신 거대한 나무), "~형국입니다", "~겁니다" 등의 단호한 점사 화법을 사용하라.

[내담자 데이터] 이름: {user_name} / 생년월일시: {birth_year}년 {birth_month}월 {birth_day}일 {birth_time}\n{astrology_data}

아래 태그를 정확히 사용하여 출력하라.

@SCORE@
{target_score}

@VERDICT@
> **[한 줄 판결]** 
지정일 하루에 대한 단 한 문장. 40자 내외, 그날 할 일이나 피할 것을 담아라. 캡처해서 올릴 수 있게 날카롭게. 물음표 금지.

@SAJU@
지정일의 금전 점수가 {target_score}점인 이유를 설명하라. 점수가 50점 이상이면 재물이 들어오는 길운으로, 미만이면 손실을 주의해야 하는 흉운으로 해석할 것. 내담자의 사주 기운이 지정일의 기운과 어떻게 부딪히거나 묶이는지 직관적인 우리말로 묘사하라. 지정일이 속한 해의 세운과 그날 일진이 모두 같은 지지와 부딪히면 반드시 그것을 첫 문장에 짚어라. (2~3문장)

@ASTRO@
제공된 수비학 숫자나 베딕 점성술(상승궁·달의 나크샤트라·현행 다샤) 중 최소 두 가지를 지목하여 점수({target_score}점)에 대한 두 번째 근거를 서늘하게 짚어라. 세운·다샤·수비학이 같은 방향을 가리키면 "이건 우연이 아닙니다"라고 교차 확인하라. 이 모드에는 타로 카드가 없으니 카드를 지어내지 마라. (2~3문장)

@SUMMARY@
이날 돈을 지키거나 불리기 위해 '절대 하지 말아야 할 행동' 1가지와 운을 올리기 위한 색상/방향을 친절하지만 단호하게 선언하라. (3문장 내외)
"""
                ph.info(f"🌌 {target_date_str}의 금전 기운을 추출하고 있습니다...")
                
                try:
                    response = client.models.generate_content(model="gemini-3.8-flash", contents=target_prompt)
                    bar.empty(); ph.empty()
                    result_text = response.text.strip()
                    
                    score = extract_section(result_text, "@SCORE@", "@VERDICT@").strip()
                    verdict_text = clean_verdict(extract_section(result_text, "@VERDICT@", "@SAJU@"))
                    saju_text = extract_section(result_text, "@SAJU@", "@ASTRO@").strip()
                    astro_text = extract_section(result_text, "@ASTRO@", "@SUMMARY@").strip()
                    summary_text = extract_section(result_text, "@SUMMARY@", None).strip()

                    verdict_block = ""
                    if verdict_text:
                        safe_verdict = html.escape(verdict_text)
                        verdict_block = f"""
                        <div style="border-left:3px solid #d4af37; background: rgba(212,175,55,0.06); padding: 14px 16px; border-radius: 6px; margin-bottom: 22px;">
                            <div style="color: #d4af37; font-size: 0.72rem; letter-spacing: 2px; font-weight: 700; margin-bottom: 8px;">ONE-LINE VERDICT · 한 줄 판결</div>
                            <div style="color: #f3e5ab; font-size: 1.12rem; font-weight: 700; line-height: 1.7;">{safe_verdict}</div>
                        </div>
                        """

                    result_html = f"""
                    <div style="background-color: #0d0e12; border: 1px solid rgba(212, 175, 55, 0.3); border-radius: 12px; padding: 25px; margin-bottom: 20px;">
                        {verdict_block}
                        <div style="text-align: center; margin-bottom: 25px;">
                            <div style="color: #64748b; font-size: 0.85rem; letter-spacing: 2px;">{target_date_str} MONEY POWER</div>
                            <div style="color: #d4af37; font-size: 3.5rem; font-weight: 800; font-family: Georgia, serif;">{score}<span style="font-size: 1.5rem; color: #64748b;"> 점</span></div>
                        </div>
                        <div style="margin-bottom: 20px;">
                            <span style="background-color: rgba(212, 175, 55, 0.15); color: #d4af37; padding: 3px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: bold; margin-right: 8px;">명식 기운</span>
                            <div style="color: #e2e8f0; line-height: 1.7; margin-top: 8px; font-size: 0.95rem;">{saju_text}</div>
                        </div>
                        <div style="margin-bottom: 25px;">
                            <span style="background-color: rgba(56, 189, 248, 0.15); color: #38bdf8; padding: 3px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: bold; margin-right: 8px;">우주 기운</span>
                            <div style="color: #e2e8f0; line-height: 1.7; margin-top: 8px; font-size: 0.95rem;">{astro_text}</div>
                        </div>
                        <div style="border-top: 1px dashed rgba(255,255,255,0.1); padding-top: 20px;">
                            <div style="color: #ef4444; font-size: 0.9rem; font-weight: bold; margin-bottom: 8px;">[ THE RAW WARNING ]</div>
                            <div style="color: #f1f5f9; line-height: 1.8; font-size: 1rem; font-weight: 500;">{summary_text}</div>
                        </div>
                    </div>
                    """
                    
                    # 💡 메모리(session_state)에 결과를 저장하고 화면을 새로고침하여 꼬임을 방지
                    st.session_state["raw_date_html"] = result_html
                    st.session_state["raw_date_completed"] = True
                    st.rerun()

                except Exception as e:
                    ph.empty(); st.error(f"운세 생성 중 오류가 발생했습니다: {e}")


    elif selected_product_id == "RAW_DEEP":
        # 💡 [핵심 해결] 딥 애널리시스도 동일하게 세션 저장 방식으로 변경
        if st.session_state.get("raw_deep_completed"):
            st.success("THE RAW DEEP ANALYSIS가 완료되었습니다.")
            display_deep_result(st.session_state["raw_deep_text"], st.session_state["raw_deep_keys"])
            
            st.markdown("---")
            if st.button("처음으로 돌아가기", use_container_width=True):
                st.session_state["raw_deep_completed"] = False
                st.session_state["checkout_product"] = "FREE"
                st.rerun()
                
        else:
            st.markdown("""
            <div class="raw-dark-card" style="text-align:center; padding:40px 20px;">
                <div class="raw-label" style="color:#d4af37;">SECURE PAYMENT</div>
                <div style="font-size:1.8rem; font-weight:700; margin:15px 0;">
                    THE RAW DEEP ANALYSIS
                </div>
                <div style="color:#aaa; font-size:0.95rem; line-height:1.7;">
                    결제가 완료되면 사주 × 베딕 × 수비학 × 타로를 4중 교차 검증한<br>
                    가장 심층적인 분석 리포트가 즉시 생성됩니다.
                </div>
                <div style="font-size:2.5rem; font-weight:800; color:#f3e5ab; margin-top:25px;">
                    990원
                </div>
            </div>
            """, unsafe_allow_html=True)

            if st.button("결제하고 심층 분석 시작하기 (테스트)", use_container_width=True):
                current_date = today_kst()
                if not user_name.strip(): st.warning("이름 또는 닉네임을 입력하십시오."); st.stop()
                upsert_user(user_email, user_name)

                ph = st.empty()
                bar = st.progress(0.0)

                loading_steps = [("결제 승인 대기 중...", 0.1), ("운명 데이터 동기화 완료...", 0.3), ("사주 명식과 수비학 구조 교차 분석 중...", 0.5), ("베딕 점성술 행성 배치 대조 중...", 0.7), ("타로 덱에서 5장의 운명 카드를 뽑는 중...", 0.9), ("최종 딥 리포트 조립 중...", 0.95)]
                for msg, progress_val in loading_steps:
                    ph.info(msg); bar.progress(progress_val); time.sleep(0.5)

                astrology_data = build_astrology_block(int(birth_year), int(birth_month), int(birth_day), birth_time, birth_city)
                drawn_keys = random.sample(MAJOR_ARCANA, PRODUCTS["RAW_DEEP"]["cards"])
                prompt = build_prompt(user_name=user_name, gender=gender, birth_place=birth_place, birth_year=int(birth_year), birth_month=int(birth_month), birth_day=int(birth_day), birth_time=birth_time, user_question=user_question, astrology_data=astrology_data, drawn_keys=drawn_keys, product_id="RAW_DEEP")
                
                bar.progress(1.0)
                ph.info("🌌 THE RAW 오라클 엔진 가동 중... 가장 깊은 진실을 추출하고 있습니다. (약 10~15초 소요)")

                try:
                    response = client.models.generate_content(model="gemini-3.8-flash", contents=prompt)
                    bar.empty(); ph.empty()
                    result_text = response.text.strip()
                    
                    st.session_state["raw_deep_text"] = result_text
                    st.session_state["raw_deep_keys"] = drawn_keys
                    st.session_state["raw_deep_completed"] = True
                    
                    save_report_to_db(user_email, "RAW_DEEP", user_question, result_text)
                    if send_result_email(user_email, user_name, result_text, "THE RAW DEEP ANALYSIS"):
                        st.caption("리딩 결과를 이메일로도 안전하게 보내드렸습니다.")
                        
                    st.rerun()
                    
                except Exception as e:
                    ph.empty(); st.error(f"리딩 생성 중 오류가 발생했습니다: {str(e)}")
