from bisect import bisect_right
import calendar
from dataclasses import dataclass
from datetime import datetime, timedelta
import os
import sqlite3
import threading
import unicodedata
import customtkinter as ctk
import matplotlib
import matplotlib.animation as animation
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np

matplotlib.use("Agg")

# --- KONFIGURACJA ---
PLIK_BAZY = "spotify_stats.db"
DATA_START = datetime(2021, 1, 1)
LIMIT_PODPOWIEDZI = 5
MIN_ZNAKOW_DO_PELNEJ_LISTY = 2

# Parametry timelapse
TOP_N_TIMELAPSE = 15
FPS_TIMELAPSE = 30
PAUZA_KONCOWA_SEKUNDY = 2.0

# Lekko szybsze mijanki na osi Y
MAX_KROK_POZYCJI_NA_KLATKE = 0.22
SZYBKOSC_REAKCJI_POZYCJI = 0.50
WYSOKOSC_PASKA = 0.72

WARIANTY_TIMELAPSE = {
    "14d_1m": {
        "etykieta": "Co 14 dni • ~1 min",
        "krok_dni": 14,
        "klatek_na_krok": 13,
        "fps": 30,
        "nazwa_paski": "spotify_timelapse_paski_14d_1min.mp4",
        "nazwa_linie": "spotify_timelapse_linie_14d_1min.mp4",
        "nazwa_liderzy": "spotify_timelapse_liderzy_14d_1min.mp4",
        "opis": "Płynniejsze, spokojne ruchy i szybki podgląd całej historii (krok co 14 dni).",
    },
    "14d_3m": {
        "etykieta": "Co 14 dni • ~3 min",
        "krok_dni": 14,
        "klatek_na_krok": 36,
        "fps": 30,
        "nazwa_paski": "spotify_timelapse_paski_14d_3min.mp4",
        "nazwa_linie": "spotify_timelapse_linie_14d_3min.mp4",
        "nazwa_liderzy": "spotify_timelapse_liderzy_14d_3min.mp4",
        "opis": "Bardzo płynne przejścia i wolniejsze tempo, żeby wygodnie śledzić zmiany (krok co 14 dni).",
    },
    "1d_1m": {
        "etykieta": "Codziennie • ~1 min",
        "krok_dni": 1,
        "klatek_na_krok": 1,
        "fps": 36,
        "nazwa_paski": "spotify_timelapse_paski_1d_1min.mp4",
        "nazwa_linie": "spotify_timelapse_linie_1d_1min.mp4",
        "nazwa_liderzy": "spotify_timelapse_liderzy_1d_1min.mp4",
        "opis": "Super dokładne daty dzienne w krótkim, dynamicznym tempie (1 klatka na dzień).",
    },
    "1d_3m": {
        "etykieta": "Codziennie • ~3 min",
        "krok_dni": 1,
        "klatek_na_krok": 2,
        "fps": 25,
        "nazwa_paski": "spotify_timelapse_paski_1d_3min.mp4",
        "nazwa_linie": "spotify_timelapse_linie_1d_3min.mp4",
        "nazwa_liderzy": "spotify_timelapse_liderzy_1d_3min.mp4",
        "opis": "Super dokładne daty dzienne i wolniejsze tempo (~3 min), żeby lepiej przeanalizować historię.",
    },
}


@dataclass
class StatystykiUtworu:
    klucz: str
    artysta: str
    tytul: str
    pelna_nazwa: str
    znormalizowana: str
    lacznie_odtworzen: int
    lacznie_minut: float
    sredni_procent: float | None
    obecna_pozycja: int | None
    najlepsza_pozycja: int | None
    data_szczytu: str | None
    odtworzenia_na_szczycie: int
    dni_na_czele: int
    pierwsze_odtworzenie: str | None
    ostatnie_odtworzenie: str | None


@dataclass
class StatystykiArtysty:
    artysta: str
    lacznie_minut: float
    lacznie_odtworzen: int
    sredni_procent: float | None


@dataclass
class WpisRankinguNaDate:
    pozycja: int
    utwor: StatystykiUtworu
    odtworzenia_na_dzien: int


@dataclass
class DaneBazy:
    utwory: list[StatystykiUtworu]
    utwory_wg_klucza: dict[str, StatystykiUtworu]
    artysci: list[StatystykiArtysty]
    min_data_str: str
    max_data_str: str
    czasy_zdarzen: list[datetime]
    klucze_zdarzen: list[str]
    wszystkie_klucze: list[str]
    kiedy_osiagnieto: dict[str, int]


def format_pozycji(pozycja: int | None, poza_tekst: str = "poza rankingiem") -> str:
    if pozycja is None:
        return poza_tekst
    return f"#{pozycja}"


def oblicz_pozycje_z_remisami(
    posortowane_klucze: list[str],
    wartosci_wg_klucza: dict[str, int],
) -> dict[str, int]:
    """
    Dla posortowanego malejąco rankingu wylicza numer pozycji (1, 1, 3...),
    gdzie identyczne wartości otrzymują ten sam numer miejsca.
    """
    wynik: dict[str, int] = {}
    biezaca_poz = 0
    poprzednia_wartosc: int | None = None

    for idx, k in enumerate(posortowane_klucze, start=1):
        w = wartosci_wg_klucza[k]
        if w != poprzednia_wartosc:
            biezaca_poz = idx
            poprzednia_wartosc = w
        wynik[k] = biezaca_poz

    return wynik


def parsuj_ts(ts_str: str) -> datetime | None:
    if not ts_str:
        return None
    clean = ts_str.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(clean)
    except ValueError:
        for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(ts_str, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def normalizuj(tekst: str) -> str:
    if not tekst:
        return ""
    tekst = tekst.lower().replace("ł", "l")
    bez_ogonkow = "".join(
        c for c in unicodedata.normalize("NFKD", tekst) if not unicodedata.combining(c)
    )
    return "".join(c for c in bez_ogonkow if c.isalnum())


def ease_in_out(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def wczytaj_dane(db_path: str, data_start: datetime) -> DaneBazy:
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    query = """
    SELECT
        h.ts,
        h.ms_played,
        u.dlugosc_ms,
        LOWER(a.nazwa) AS art_low,
        LOWER(u.tytul) AS tyt_low,
        a.nazwa,
        u.tytul
    FROM historia_odtworzen h
    JOIN utwory u ON h.spotify_track_uri = u.spotify_track_uri
    JOIN artysci a ON u.artysta_id = a.id
    ORDER BY h.ts ASC
    """
    cursor.execute(query)
    rows = cursor.fetchall()
    conn.close()

    meta: dict[str, tuple[str, str]] = {}
    pierwsze_dt: dict[str, datetime] = {}
    ostatnie_dt_utworu: dict[str, datetime] = {}
    suma_ms_utworu: dict[str, int] = {}
    procenty_utworu: dict[str, list[float]] = {}

    artysta_org_map: dict[str, str] = {}
    suma_ms_artysty: dict[str, int] = {}
    odtw_artysty: dict[str, int] = {}
    procenty_artysty: dict[str, list[float]] = {}

    zdarzenia: list[tuple[datetime, str]] = []

    for ts_str, ms_played, dlugosc_ms, art_low, tyt_low, art_org, tyt_org in rows:
        dt = parsuj_ts(ts_str)
        if dt is None:
            continue

        ms = int(ms_played or 0)
        klucz = f"{art_low}|||{tyt_low}"

        if klucz not in meta:
            meta[klucz] = (art_org, tyt_org)
        if klucz not in pierwsze_dt or dt < pierwsze_dt[klucz]:
            pierwsze_dt[klucz] = dt
        if klucz not in ostatnie_dt_utworu or dt > ostatnie_dt_utworu[klucz]:
            ostatnie_dt_utworu[klucz] = dt

        suma_ms_utworu[klucz] = suma_ms_utworu.get(klucz, 0) + ms

        if art_low not in artysta_org_map:
            artysta_org_map[art_low] = art_org
        suma_ms_artysty[art_low] = suma_ms_artysty.get(art_low, 0) + ms
        odtw_artysty[art_low] = odtw_artysty.get(art_low, 0) + 1

        if dlugosc_ms and dlugosc_ms > 0 and ms > 0:
            pct = min(100.0, (ms / float(dlugosc_ms)) * 100.0)
            procenty_utworu.setdefault(klucz, []).append(pct)
            procenty_artysty.setdefault(art_low, []).append(pct)

        zdarzenia.append((dt, klucz))

    if not zdarzenia:
        return DaneBazy([], {}, [], "2021-01-01", "2021-01-01", [], [], [], {})

    zdarzenia.sort(key=lambda x: x[0])
    ostatnie_dt_bazy = zdarzenia[-1][0]

    dzien_start = data_start.replace(hour=0, minute=0, second=0, microsecond=0)
    dzien_koniec = ostatnie_dt_bazy.replace(hour=0, minute=0, second=0, microsecond=0)
    if dzien_koniec < dzien_start:
        dzien_start = dzien_koniec

    dni: list[datetime] = []
    cur = dzien_start
    while cur <= dzien_koniec:
        dni.append(cur)
        cur += timedelta(days=1)
    if not dni or (ostatnie_dt_bazy - dni[-1]).total_seconds() > 1:
        dni.append(ostatnie_dt_bazy)

    czasy_zdarzen = [z[0] for z in zdarzenia]
    klucze_zdarzen = [z[1] for z in zdarzenia]

    liczniki: dict[str, int] = {k: 0 for k in meta}
    kiedy_osiagnieto: dict[str, int] = {}
    najlepsza_poz: dict[str, int] = {}
    data_szczytu: dict[str, str] = {}
    odtw_na_szczycie: dict[str, int] = {}
    dni_na_czele: dict[str, int] = {}

    idx_poprzedni = 0
    poprzedni_ranking: list[str] = []
    poprzednie_pozycje: dict[str, int] = {}

    for granica_dt in dni:
        idx_nowy = bisect_right(czasy_zdarzen, granica_dt)
        zmiana_w_dniu = False

        for i in range(idx_poprzedni, idx_nowy):
            k = klucze_zdarzen[i]
            liczniki[k] = liczniki.get(k, 0) + 1
            kiedy_osiagnieto[k] = i
            zmiana_w_dniu = True

        idx_poprzedni = idx_nowy

        if zmiana_w_dniu or not poprzedni_ranking:
            ranking = sorted(
                (k for k, cnt in liczniki.items() if cnt > 0),
                key=lambda k: (-liczniki[k], kiedy_osiagnieto.get(k, 10**12)),
            )
            poprzedni_ranking = ranking
            poprzednie_pozycje = oblicz_pozycje_z_remisami(poprzedni_ranking, liczniki)

        for k, poz_idx in poprzednie_pozycje.items():
            if poz_idx == 1:
                dni_na_czele[k] = dni_na_czele.get(k, 0) + 1

        data_str = granica_dt.strftime("%Y-%m-%d")
        for k, pozycja_idx in poprzednie_pozycje.items():
            cnt = liczniki[k]
            if k not in najlepsza_poz or pozycja_idx < najlepsza_poz[k]:
                najlepsza_poz[k] = pozycja_idx
                data_szczytu[k] = data_str
                odtw_na_szczycie[k] = cnt

    utwory: list[StatystykiUtworu] = []
    utwory_wg_klucza: dict[str, StatystykiUtworu] = {}

    for klucz, (art_org, tyt_org) in meta.items():
        pelna = f"{art_org} - {tyt_org}"
        pct_list = procenty_utworu.get(klucz)
        sr_pct = (sum(pct_list) / len(pct_list)) if pct_list else None
        lacznie_min = suma_ms_utworu.get(klucz, 0) / 60000.0

        stat = StatystykiUtworu(
            klucz=klucz,
            artysta=art_org,
            tytul=tyt_org,
            pelna_nazwa=pelna,
            znormalizowana=normalizuj(pelna),
            lacznie_odtworzen=liczniki.get(klucz, 0),
            lacznie_minut=lacznie_min,
            sredni_procent=sr_pct,
            obecna_pozycja=poprzednie_pozycje.get(klucz),
            najlepsza_pozycja=najlepsza_poz.get(klucz),
            data_szczytu=data_szczytu.get(klucz),
            odtworzenia_na_szczycie=odtw_na_szczycie.get(klucz, 0),
            dni_na_czele=dni_na_czele.get(klucz, 0),
            pierwsze_odtworzenie=(
                pierwsze_dt[klucz].strftime("%Y-%m-%d") if klucz in pierwsze_dt else None
            ),
            ostatnie_odtworzenie=(
                ostatnie_dt_utworu[klucz].strftime("%Y-%m-%d")
                if klucz in ostatnie_dt_utworu
                else None
            ),
        )
        utwory.append(stat)
        utwory_wg_klucza[klucz] = stat

    utwory.sort(
        key=lambda u: (-u.lacznie_odtworzen, kiedy_osiagnieto.get(u.klucz, 10**12))
    )

    artysci: list[StatystykiArtysty] = []
    for art_low, art_org in artysta_org_map.items():
        pct_list = procenty_artysty.get(art_low)
        sr_pct = (sum(pct_list) / len(pct_list)) if pct_list else None
        artysci.append(
            StatystykiArtysty(
                artysta=art_org,
                lacznie_minut=suma_ms_artysty.get(art_low, 0) / 60000.0,
                lacznie_odtworzen=odtw_artysty.get(art_low, 0),
                sredni_procent=sr_pct,
            )
        )
    artysci.sort(key=lambda a: (-a.lacznie_minut, a.artysta.lower()))

    return DaneBazy(
        utwory=utwory,
        utwory_wg_klucza=utwory_wg_klucza,
        artysci=artysci,
        min_data_str=dzien_start.strftime("%Y-%m-%d"),
        max_data_str=ostatnie_dt_bazy.strftime("%Y-%m-%d"),
        czasy_zdarzen=czasy_zdarzen,
        klucze_zdarzen=klucze_zdarzen,
        wszystkie_klucze=list(meta.keys()),
        kiedy_osiagnieto=kiedy_osiagnieto,
    )


def policz_ranking_na_dzien(dane: DaneBazy, data_str: str) -> list[WpisRankinguNaDate]:
    dt_granica = datetime.strptime(data_str, "%Y-%m-%d").replace(
        hour=23, minute=59, second=59, microsecond=999999
    )
    idx_koniec = bisect_right(dane.czasy_zdarzen, dt_granica)

    liczniki: dict[str, int] = {}
    kiedy_do_dnia: dict[str, int] = {}
    for i in range(idx_koniec):
        k = dane.klucze_zdarzen[i]
        liczniki[k] = liczniki.get(k, 0) + 1
        kiedy_do_dnia[k] = i

    posortowane = sorted(
        (k for k, cnt in liczniki.items() if cnt > 0),
        key=lambda k: (-liczniki[k], kiedy_do_dnia.get(k, 10**12)),
    )
    pozycje_z_remisami = oblicz_pozycje_z_remisami(posortowane, liczniki)

    wpisy: list[WpisRankinguNaDate] = []
    for k in posortowane:
        utwor = dane.utwory_wg_klucza.get(k)
        if utwor is not None:
            wpisy.append(
                WpisRankinguNaDate(
                    pozycja=pozycje_z_remisami[k],
                    utwor=utwor,
                    odtworzenia_na_dzien=liczniki[k],
                )
            )
    return wpisy


def zbuduj_serie_do_timelapsa(dane: DaneBazy, krok_dni: int):
    if not dane.czasy_zdarzen:
        return [], {}, {}

    t0 = DATA_START.replace(hour=0, minute=0, second=0, microsecond=0)
    ostatnie_dt = dane.czasy_zdarzen[-1]
    data_koniec = max(ostatnie_dt, datetime.now())

    punkty_czasu: list[datetime] = []
    cur = t0
    while cur <= data_koniec:
        punkty_czasu.append(cur)
        cur += timedelta(days=krok_dni)

    if len(punkty_czasu) < 2:
        punkty_czasu.append(t0 + timedelta(days=max(1, krok_dni)))

    if (ostatnie_dt - punkty_czasu[-1]).total_seconds() > 1:
        punkty_czasu.append(ostatnie_dt)

    liczniki_biezace: dict[str, int] = {}
    kiedy_osiagnieto: dict[str, int] = {}
    seria: dict[str, list[int]] = {k: [] for k in dane.wszystkie_klucze}
    idx_poprzedni = 0

    for granica_dt in punkty_czasu:
        idx_nowy = bisect_right(dane.czasy_zdarzen, granica_dt)
        for i in range(idx_poprzedni, idx_nowy):
            k = dane.klucze_zdarzen[i]
            liczniki_biezace[k] = liczniki_biezace.get(k, 0) + 1
            kiedy_osiagnieto[k] = i
        idx_poprzedni = idx_nowy

        for k in seria:
            seria[k].append(liczniki_biezace.get(k, 0))

    return punkty_czasu, seria, kiedy_osiagnieto


def zbuduj_serie_dni_na_czele(dane: DaneBazy, krok_dni: int):
    """Buduje narastającą liczbę dni spędzonych na 1. miejscu w poszczególnych węzłach czasowych."""
    if not dane.czasy_zdarzen:
        return [], {}, {}

    t0 = DATA_START.replace(hour=0, minute=0, second=0, microsecond=0)
    ostatnie_dt = dane.czasy_zdarzen[-1]
    data_koniec = max(ostatnie_dt, datetime.now())

    punkty_czasu: list[datetime] = []
    cur = t0
    while cur <= data_koniec:
        punkty_czasu.append(cur)
        cur += timedelta(days=krok_dni)

    if len(punkty_czasu) < 2:
        punkty_czasu.append(t0 + timedelta(days=max(1, krok_dni)))

    if (ostatnie_dt - punkty_czasu[-1]).total_seconds() > 1:
        punkty_czasu.append(ostatnie_dt)

    dni_symulacji: list[datetime] = []
    d_cur = t0
    d_koniec = data_koniec.replace(hour=0, minute=0, second=0, microsecond=0)
    while d_cur <= d_koniec:
        dni_symulacji.append(d_cur)
        d_cur += timedelta(days=1)

    liczniki_dzienne: dict[str, int] = {}
    kiedy_osiagnieto: dict[str, int] = {}
    lider_dni_kumulacja: dict[str, int] = {k: 0 for k in dane.wszystkie_klucze}
    seria: dict[str, list[int]] = {k: [] for k in dane.wszystkie_klucze}

    idx_zdarzen = 0
    idx_wezla = 0
    n_wezlow = len(punkty_czasu)

    for dzien_dt in dni_symulacji:
        koniec_dnia = dzien_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        idx_nowy = bisect_right(dane.czasy_zdarzen, koniec_dnia)
        for i in range(idx_zdarzen, idx_nowy):
            k = dane.klucze_zdarzen[i]
            liczniki_dzienne[k] = liczniki_dzienne.get(k, 0) + 1
            kiedy_osiagnieto[k] = i
        idx_zdarzen = idx_nowy

        if liczniki_dzienne:
            max_cnt = max(liczniki_dzienne.values())
            if max_cnt > 0:
                for k, cnt in liczniki_dzienne.items():
                    if cnt == max_cnt:
                        lider_dni_kumulacja[k] = lider_dni_kumulacja.get(k, 0) + 1

        while idx_wezla < n_wezlow and punkty_czasu[idx_wezla] <= koniec_dnia:
            for k in seria:
                seria[k].append(lider_dni_kumulacja.get(k, 0))
            idx_wezla += 1

    while idx_wezla < n_wezlow:
        for k in seria:
            seria[k].append(lider_dni_kumulacja.get(k, 0))
        idx_wezla += 1

    return punkty_czasu, seria, kiedy_osiagnieto


def _renderuj_wykres_paskowy(
    punkty_czasu,
    seria,
    kandydaci,
    kiedy_osiagnieto,
    etykiety_pelne,
    etykiety_krotkie,
    klatek_na_krok: int,
    fps: int,
    wyjscie: str,
    etykieta_osi_x: str,
    on_postep,
):
    n_krokow = len(punkty_czasu) - 1
    klatki: list[dict] = []

    docelowy_x = 0.84
    poprzedni_x_max = 10.0
    pozycje_biezace = {k: float(TOP_N_TIMELAPSE + 1) for k in kandydaci}

    def _krok_paskowy(wartosci_dict: dict, data_str: str, prev_x: float):
        max_val = max((v for v in wartosci_dict.values()), default=1.0)
        max_val = max(1.0, max_val)
        cel_x = max(5.0, max_val / docelowy_x)
        x_max = prev_x + (cel_x - prev_x) * 0.22

        posort = sorted(
            kandydaci,
            key=lambda k: (-wartosci_dict[k], kiedy_osiagnieto.get(k, 10**12)),
        )
        docelowe = {}
        for idx, k in enumerate(posort):
            if wartosci_dict[k] <= 0:
                docelowe[k] = float(TOP_N_TIMELAPSE + 1.5)
            elif idx < TOP_N_TIMELAPSE:
                docelowe[k] = float(idx)
            else:
                docelowe[k] = float(TOP_N_TIMELAPSE + 1.0)

        maks_rozn = 0.0
        for k in kandydaci:
            akt = pozycje_biezace[k]
            cel = docelowe[k]
            rozn = cel - akt
            maks_rozn = max(maks_rozn, abs(rozn))
            krok = float(
                np.clip(
                    rozn * SZYBKOSC_REAKCJI_POZYCJI,
                    -MAX_KROK_POZYCJI_NA_KLATKE,
                    MAX_KROK_POZYCJI_NA_KLATKE,
                )
            )
            nowa = akt + krok
            if abs(cel - nowa) < 0.01:
                nowa = cel
            pozycje_biezace[k] = nowa

        return {
            "data_str": data_str,
            "x_max": x_max,
            "wartosci": dict(wartosci_dict),
            "pozycje": dict(pozycje_biezace),
        }, x_max, maks_rozn

    for s in range(n_krokow):
        dt0, dt1 = punkty_czasu[s], punkty_czasu[s + 1]
        for f in range(klatek_na_krok):
            w = 1.0 if klatek_na_krok == 1 else ease_in_out(f / klatek_na_krok)
            wart = {
                k: seria[k][s] + (seria[k][s + 1] - seria[k][s]) * w for k in kandydaci
            }
            delta_s = (dt1 - dt0).total_seconds() * w
            d_str = (dt0 + timedelta(seconds=delta_s)).strftime("%Y-%m-%d")
            klt, poprzedni_x_max, _ = _krok_paskowy(wart, d_str, poprzedni_x_max)
            klatki.append(klt)

    wart_final = {k: float(seria[k][-1]) for k in kandydaci}
    data_final = punkty_czasu[-1].strftime("%Y-%m-%d")
    dogrywka = max(1, int(round(PAUZA_KONCOWA_SEKUNDY * fps)))
    maks_rozn = 0.0
    for _ in range(dogrywka):
        klt, poprzedni_x_max, maks_rozn = _krok_paskowy(
            wart_final, data_final, poprzedni_x_max
        )
        klatki.append(klt)
    extra = 0
    while maks_rozn > 0.015 and extra < fps:
        klt, poprzedni_x_max, maks_rozn = _krok_paskowy(
            wart_final, data_final, poprzedni_x_max
        )
        klatki.append(klt)
        extra += 1

    plt.style.use("dark_background")
    fig, ax = plt.subplots(figsize=(13.5, 8.0), dpi=120)
    fig.subplots_adjust(left=0.05, right=0.96, top=0.88, bottom=0.10)
    cmap = plt.get_cmap("tab20")
    kolory = {k: cmap(i % 20) for i, k in enumerate(kandydaci)}

    paski, teksty_srodek, teksty_wart = {}, {}, {}
    for k in kandydaci:
        bar = patches.FancyBboxPatch(
            (0.0, 0.0),
            width=0.0,
            height=WYSOKOSC_PASKA,
            boxstyle="round,pad=0.02,rounding_size=0.12",
            facecolor=kolory[k],
            edgecolor="none",
            alpha=0.92,
        )
        ax.add_patch(bar)
        paski[k] = bar
        teksty_srodek[k] = ax.text(
            0.0, 0.0, "", color="#0D0F14", fontsize=10, fontweight="bold", va="center", ha="left"
        )
        teksty_wart[k] = ax.text(
            0.0, 0.0, "", color="#F8F9FA", fontsize=10, fontweight="bold", va="center", ha="left"
        )

    data_badge = ax.text(
        0.99,
        1.05,
        "",
        transform=ax.transAxes,
        fontsize=13,
        fontweight="bold",
        color="#FFD166",
        ha="right",
        va="center",
    )
    ax.set_title(
        f"Spotify TOP {TOP_N_TIMELAPSE}",
        fontsize=15,
        fontweight="bold",
        loc="left",
        pad=18,
    )
    ax.set_xlabel(etykieta_osi_x)
    ax.set_yticks([])
    ax.set_ylim(TOP_N_TIMELAPSE - 0.35, -0.85)
    ax.grid(axis="x", linestyle="--", alpha=0.22)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)

    def update_paski(frame_idx):
        klt = klatki[frame_idx]
        x_max = klt["x_max"]
        wart = klt["wartosci"]
        poz = klt["pozycje"]
        ax.set_xlim(0.0, x_max)
        data_badge.set_text(klt["data_str"])
        odstep_x = x_max * 0.012

        for k in kandydaci:
            p = poz[k]
            v = wart[k]
            if v <= 0 or p > TOP_N_TIMELAPSE + 0.4:
                paski[k].set_visible(False)
                teksty_srodek[k].set_text("")
                teksty_wart[k].set_text("")
                continue
            paski[k].set_visible(True)
            paski[k].set_x(0.0)
            paski[k].set_y(p - WYSOKOSC_PASKA / 2.0)
            paski[k].set_width(max(0.0, v))
            paski[k].set_zorder(2 + (TOP_N_TIMELAPSE - p))

            miejsce = int(np.clip(round(p) + 1, 1, TOP_N_TIMELAPSE))
            udzial = v / x_max if x_max > 0 else 0.0
            if udzial >= 0.24:
                napis = f"#{miejsce}  {etykiety_pelne.get(k, k)}"
                if len(napis) > 48:
                    napis = napis[:45] + "..."
                teksty_srodek[k].set_position((odstep_x, p))
                teksty_srodek[k].set_text(napis)
                teksty_srodek[k].set_zorder(5 + (TOP_N_TIMELAPSE - p))
                teksty_wart[k].set_position((v + odstep_x, p))
                teksty_wart[k].set_text(f"{int(round(v))}")
                teksty_wart[k].set_zorder(5 + (TOP_N_TIMELAPSE - p))
            else:
                krotka = f"#{miejsce} {etykiety_krotkie.get(k, k)}"
                if len(krotka) > 24:
                    krotka = krotka[:21] + "..."
                teksty_srodek[k].set_text("")
                teksty_wart[k].set_position((v + odstep_x, p))
                teksty_wart[k].set_text(f"{krotka}  ({int(round(v))})")
                teksty_wart[k].set_zorder(5 + (TOP_N_TIMELAPSE - p))

        if frame_idx % 5 == 0 or frame_idx == len(klatki) - 1:
            on_postep(min(0.95, (frame_idx + 1) / max(1, len(klatki)) * 0.95))

        return (
            list(paski.values())
            + list(teksty_srodek.values())
            + list(teksty_wart.values())
            + [data_badge]
        )

    anim = animation.FuncAnimation(
        fig, update_paski, frames=len(klatki), interval=1000 / fps, blit=False
    )
    writer = animation.FFMpegWriter(fps=fps, bitrate=2500)
    anim.save(wyjscie, writer=writer)
    plt.close(fig)
    on_postep(1.0)


def renderuj_timelapse_mp4(
    dane: DaneBazy,
    tryb: str,
    krok_dni: int,
    klatek_na_krok: int,
    fps: int,
    wyjscie: str,
    on_postep,
):
    if tryb == "liderzy":
        punkty_czasu, seria, kiedy_osiagnieto = zbuduj_serie_dni_na_czele(dane, krok_dni)
        etykieta_osi_x = "Liczba dni na 1. miejscu"
    else:
        punkty_czasu, seria, kiedy_osiagnieto = zbuduj_serie_do_timelapsa(dane, krok_dni)
        etykieta_osi_x = "Łączna liczba odtworzeń"

    if not punkty_czasu or not seria:
        raise RuntimeError("Brak danych do wygenerowania timelapse'a.")

    klucze = list(seria.keys())
    liczba_krokow_czasu = len(next(iter(seria.values())))
    wybrane = set()
    for step in range(liczba_krokow_czasu):
        ranking = sorted(
            klucze,
            key=lambda k: (-seria[k][step], kiedy_osiagnieto.get(k, 10**12)),
        )
        for k in ranking[: TOP_N_TIMELAPSE + 3]:
            if seria[k][step] > 0:
                wybrane.add(k)

    kandydaci = sorted(
        wybrane,
        key=lambda k: (-seria[k][-1], kiedy_osiagnieto.get(k, 10**12)),
    )
    if not kandydaci:
        raise RuntimeError("Nie znaleziono żadnych utworów w zadanym zakresie.")

    etykiety_pelne = {
        k: dane.utwory_wg_klucza[k].pelna_nazwa for k in kandydaci if k in dane.utwory_wg_klucza
    }
    etykiety_krotkie = {
        k: dane.utwory_wg_klucza[k].tytul for k in kandydaci if k in dane.utwory_wg_klucza
    }

    if tryb in ("paski", "liderzy"):
        _renderuj_wykres_paskowy(
            punkty_czasu=punkty_czasu,
            seria=seria,
            kandydaci=kandydaci,
            kiedy_osiagnieto=kiedy_osiagnieto,
            etykiety_pelne=etykiety_pelne,
            etykiety_krotkie=etykiety_krotkie,
            klatek_na_krok=klatek_na_krok,
            fps=fps,
            wyjscie=wyjscie,
            etykieta_osi_x=etykieta_osi_x,
            on_postep=on_postep,
        )
        return

    n_krokow = len(punkty_czasu) - 1
    klatki: list[dict] = []
    t0 = punkty_czasu[0]
    x_wezly = [(dt - t0).total_seconds() / 86400.0 for dt in punkty_czasu]
    poprzedni_max_y = 10.0
    docelowy_y = 0.85
    docelowy_x = 0.86
    okno_dni = 365.0

    for s in range(n_krokow):
        x_start, x_koniec = x_wezly[s], x_wezly[s + 1]
        for f in range(klatek_na_krok):
            w = 1.0 if klatek_na_krok == 1 else ease_in_out(f / klatek_na_krok)
            x_akt = x_start + (x_koniec - x_start) * w
            x_min = max(0.0, x_akt - okno_dni)
            widoczny = max(30.0, x_akt - x_min)
            x_max = x_min + (widoczny / docelowy_x)

            wart_akt = {}
            max_w = 1.0
            for k in kandydaci:
                val = seria[k][s] + (seria[k][s + 1] - seria[k][s]) * w
                wart_akt[k] = val
                if val > max_w:
                    max_w = val

            cel_y = max(10.0, max_w / docelowy_y)
            y_top = poprzedni_max_y + (cel_y - poprzedni_max_y) * 0.25
            poprzedni_max_y = y_top

            top_klt = sorted(
                wart_akt.items(),
                key=lambda kv: (-kv[1], kiedy_osiagnieto.get(kv[0], 10**12)),
            )[:TOP_N_TIMELAPSE]
            klatki.append({
                "x_akt": x_akt,
                "x_min": x_min,
                "x_max": x_max,
                "y_top": y_top,
                "data_str": (t0 + timedelta(days=x_akt)).strftime("%Y-%m-%d"),
                "wartosci": wart_akt,
                "top_w_klatce": [k for k, v in top_klt if v > 0],
            })

    x_ost = x_wezly[-1]
    wart_ost = {k: float(seria[k][-1]) for k in kandydaci}
    y_top_ost = max(10.0, max(wart_ost.values(), default=1.0) / docelowy_y)
    x_min_ost = max(0.0, x_ost - okno_dni)
    widoczny_ost = max(30.0, x_ost - x_min_ost)
    x_max_ost = x_min_ost + (widoczny_ost / docelowy_x)
    top_ost = sorted(
        wart_ost.items(),
        key=lambda kv: (-kv[1], kiedy_osiagnieto.get(kv[0], 10**12)),
    )[:TOP_N_TIMELAPSE]
    klatka_ost = {
        "x_akt": x_ost,
        "x_min": x_min_ost,
        "x_max": x_max_ost,
        "y_top": y_top_ost,
        "data_str": punkty_czasu[-1].strftime("%Y-%m-%d"),
        "wartosci": wart_ost,
        "top_w_klatce": [k for k, v in top_ost if v > 0],
    }
    klatki.extend(
        [dict(klatka_ost) for _ in range(max(1, int(round(PAUZA_KONCOWA_SEKUNDY * fps))))]
    )

    plt.style.use("dark_background")
    fig, ax = plt.subplots(figsize=(13.5, 7.8), dpi=120)
    fig.subplots_adjust(right=0.72)
    cmap = plt.get_cmap("tab20")
    kolory = {k: cmap(i % 20) for i, k in enumerate(kandydaci)}

    linie, kropki, etykiety_krop = {}, {}, {}
    for k in kandydaci:
        (ln,) = ax.plot([], [], lw=2.2, color=kolory[k], alpha=0.85)
        (kr,) = ax.plot([], [], "o", markersize=6, color=kolory[k], alpha=0.95)
        et = ax.text(
            0.0,
            0.0,
            "",
            fontsize=8,
            fontweight="bold",
            color=kolory[k],
            ha="right",
            va="bottom",
            bbox=dict(boxstyle="round,pad=0.15", facecolor="#121218", edgecolor="none", alpha=0.70),
        )
        linie[k], kropki[k], etykiety_krop[k] = ln, kr, et

    etykiety_tab = [
        ax.text(1.01, 0.5, "", transform=ax.transAxes, va="center", ha="left", fontsize=9)
        for _ in range(TOP_N_TIMELAPSE)
    ]
    data_badge = ax.text(
        0.02,
        0.94,
        "",
        transform=ax.transAxes,
        fontsize=13,
        fontweight="bold",
        color="#FFD166",
    )
    ax.set_title(f"Spotify TOP {TOP_N_TIMELAPSE}", fontsize=15, fontweight="bold", pad=14)
    ax.set_xlabel("Czas")
    ax.set_ylabel("Łączna liczba odtworzeń")
    ax.grid(True, linestyle="--", alpha=0.2)

    x_arr = np.array(x_wezly, dtype=float)

    def update_linie(frame_idx):
        klt = klatki[frame_idx]
        x_akt, x_min, x_max, y_top = klt["x_akt"], klt["x_min"], klt["x_max"], klt["y_top"]
        ax.set_xlim(x_min, x_max)
        ax.set_ylim(0, y_top)

        tick_pos = np.linspace(x_min, x_akt, 5)
        ax.set_xticks(tick_pos)
        ax.set_xticklabels([(t0 + timedelta(days=float(p))).strftime("%Y-%m") for p in tick_pos])
        data_badge.set_text(klt["data_str"])

        aktywne = set(klt["top_w_klatce"])
        odstep_y = y_top * 0.014
        x_tekstu = x_akt - (x_max - x_min) * 0.006

        for k in kandydaci:
            y_arr = np.array(seria[k], dtype=float)
            maska = x_arr <= x_akt
            xs = list(x_arr[maska])
            ys = list(y_arr[maska])
            y_biez = klt["wartosci"][k]
            if not xs or xs[-1] < x_akt:
                xs.append(x_akt)
                ys.append(y_biez)
            else:
                ys[-1] = y_biez

            w_top = k in aktywne
            linie[k].set_data(xs, ys)
            linie[k].set_alpha(0.95 if w_top else 0.14)
            linie[k].set_linewidth(2.5 if w_top else 1.1)

            if y_biez > 0 and w_top:
                kropki[k].set_data([x_akt], [y_biez])
                kropki[k].set_alpha(1.0)
                kr_txt = etykiety_krotkie.get(k, k)
                if len(kr_txt) > 22:
                    kr_txt = kr_txt[:19] + "..."
                etykiety_krop[k].set_position((x_tekstu, y_biez + odstep_y))
                etykiety_krop[k].set_text(kr_txt)
            else:
                kropki[k].set_data([], [])
                etykiety_krop[k].set_text("")

        posort = sorted(
            [(k, klt["wartosci"][k]) for k in klt["top_w_klatce"]],
            key=lambda kv: (-kv[1], kiedy_osiagnieto.get(kv[0], 10**12)),
        )
        for i in range(TOP_N_TIMELAPSE):
            if i < len(posort):
                k, val = posort[i]
                nazwa = etykiety_pelne.get(k, k)
                if len(nazwa) > 28:
                    nazwa = nazwa[:25] + "..."
                etykiety_tab[i].set_position((1.015, 0.95 - i * (0.90 / TOP_N_TIMELAPSE)))
                etykiety_tab[i].set_text(f"{i+1:2d}. {nazwa} ({int(round(val))})")
                etykiety_tab[i].set_color(kolory[k])
            else:
                etykiety_tab[i].set_text("")

        if frame_idx % 5 == 0 or frame_idx == len(klatki) - 1:
            on_postep(min(0.95, (frame_idx + 1) / max(1, len(klatki)) * 0.95))

        return (
            list(linie.values())
            + list(kropki.values())
            + list(etykiety_krop.values())
            + etykiety_tab
            + [data_badge]
        )

    anim = animation.FuncAnimation(
        fig, update_linie, frames=len(klatki), interval=1000 / fps, blit=False
    )
    writer = animation.FFMpegWriter(fps=fps, bitrate=2500)
    anim.save(wyjscie, writer=writer)
    plt.close(fig)
    on_postep(1.0)


class OknoKalendarza(ctk.CTkToplevel):
    """Kalendarz z możliwością kliknięcia nagłówka, aby przejść do wyboru miesięcy lub lat."""

    def __init__(self, master, start_dt: datetime, min_dt: datetime, max_dt: datetime, on_wybierz_date):
        super().__init__(master)
        self.title("Wybierz datę")
        self.geometry("320x310")
        self.resizable(False, False)
        self.lift()
        self.attributes("-topmost", True)
        self.after(150, lambda: self.attributes("-topmost", False) if self.winfo_exists() else None)
        self.grab_set()

        self.min_dt = min_dt
        self.max_dt = max_dt
        self.on_wybierz_date = on_wybierz_date
        self.rok = start_dt.year
        self.miesiac = start_dt.month
        self.tryb_widoku = "dni"
        self.dekada_start = (self.rok // 12) * 12

        self.grid_columnconfigure(0, weight=1)
        self._zbuduj_ui()
        self._rysuj_widok()

    def _zbuduj_ui(self):
        naglowek = ctk.CTkFrame(self, fg_color="transparent")
        naglowek.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        naglowek.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(naglowek, text="<", width=34, command=self._cofnij_zakres).grid(row=0, column=0)
        self.btn_naglowek = ctk.CTkButton(
            naglowek,
            text="",
            fg_color="transparent",
            hover_color=("gray80", "gray25"),
            text_color=("black", "white"),
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._przelacz_poziom_widoku,
        )
        self.btn_naglowek.grid(row=0, column=1)
        ctk.CTkButton(naglowek, text=">", width=34, command=self._dalej_zakres).grid(row=0, column=2)

        self.siatka = ctk.CTkFrame(self, fg_color="transparent")
        self.siatka.grid(row=1, column=0, padx=10, pady=4)

    def _przelacz_poziom_widoku(self):
        if self.tryb_widoku == "dni":
            self.tryb_widoku = "miesiace"
        elif self.tryb_widoku == "miesiace":
            self.tryb_widoku = "lata"
            self.dekada_start = (self.rok // 12) * 12
        else:
            self.tryb_widoku = "dni"
        self._rysuj_widok()

    def _cofnij_zakres(self):
        if self.tryb_widoku == "dni":
            if self.miesiac == 1:
                self.miesiac = 12
                self.rok -= 1
            else:
                self.miesiac -= 1
        elif self.tryb_widoku == "miesiace":
            self.rok -= 1
        else:
            self.dekada_start -= 12
        self._rysuj_widok()

    def _dalej_zakres(self):
        if self.tryb_widoku == "dni":
            if self.miesiac == 12:
                self.miesiac = 1
                self.rok += 1
            else:
                self.miesiac += 1
        elif self.tryb_widoku == "miesiace":
            self.rok += 1
        else:
            self.dekada_start += 12
        self._rysuj_widok()

    def _rysuj_widok(self):
        for w in self.siatka.winfo_children():
            w.destroy()

        nazwy_mies = [
            "", "Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
            "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień",
        ]
        krotkie_mies = [
            "", "Sty", "Lut", "Mar", "Kwi", "Maj", "Cze",
            "Lip", "Sie", "Wrz", "Paź", "Lis", "Gru",
        ]

        if self.tryb_widoku == "dni":
            self.btn_naglowek.configure(text=f"{nazwy_mies[self.miesiac]} {self.rok} ▾")
            dni_tyg = ["Pn", "Wt", "Śr", "Cz", "Pt", "So", "Nd"]
            for col, d_txt in enumerate(dni_tyg):
                ctk.CTkLabel(
                    self.siatka, text=d_txt, width=36, font=ctk.CTkFont(size=11, weight="bold")
                ).grid(row=0, column=col, padx=1, pady=2)

            cal = calendar.Calendar(firstweekday=0)
            for row_idx, tydzien in enumerate(cal.monthdayscalendar(self.rok, self.miesiac), start=1):
                for col_idx, dzien in enumerate(tydzien):
                    if dzien == 0:
                        ctk.CTkLabel(self.siatka, text="", width=36, height=28).grid(
                            row=row_idx, column=col_idx, padx=1, pady=1
                        )
                        continue
                    kand_dt = datetime(self.rok, self.miesiac, dzien)
                    aktywny = self.min_dt.date() <= kand_dt.date() <= self.max_dt.date()
                    ctk.CTkButton(
                        self.siatka,
                        text=str(dzien),
                        width=36,
                        height=28,
                        state="normal" if aktywny else "disabled",
                        command=lambda d=kand_dt: self._wybierz_dzien(d),
                    ).grid(row=row_idx, column=col_idx, padx=1, pady=1)

        elif self.tryb_widoku == "miesiace":
            self.btn_naglowek.configure(text=f"{self.rok} ▾")
            for m in range(1, 13):
                r = (m - 1) // 3
                c = (m - 1) % 3
                pocz_mies = datetime(self.rok, m, 1).date()
                kon_mies = datetime(self.rok, m, calendar.monthrange(self.rok, m)[1]).date()
                aktywny = not (kon_mies < self.min_dt.date() or pocz_mies > self.max_dt.date())
                ctk.CTkButton(
                    self.siatka,
                    text=krotkie_mies[m],
                    width=84,
                    height=44,
                    state="normal" if aktywny else "disabled",
                    command=lambda mies=m: self._wybierz_miesiac(mies),
                ).grid(row=r, column=c, padx=4, pady=4)

        else:
            koniec_dek = self.dekada_start + 11
            self.btn_naglowek.configure(text=f"{self.dekada_start}–{koniec_dek}")
            for i in range(12):
                rok_kand = self.dekada_start + i
                r = i // 3
                c = i % 3
                pocz_rok = datetime(rok_kand, 1, 1).date()
                kon_rok = datetime(rok_kand, 12, 31).date()
                aktywny = not (kon_rok < self.min_dt.date() or pocz_rok > self.max_dt.date())
                ctk.CTkButton(
                    self.siatka,
                    text=str(rok_kand),
                    width=84,
                    height=44,
                    state="normal" if aktywny else "disabled",
                    command=lambda rk=rok_kand: self._wybierz_rok(rk),
                ).grid(row=r, column=c, padx=4, pady=4)

    def _wybierz_dzien(self, dt: datetime):
        self.on_wybierz_date(dt)
        self.destroy()

    def _wybierz_miesiac(self, miesiac: int):
        self.miesiac = miesiac
        self.tryb_widoku = "dni"
        self._rysuj_widok()

    def _wybierz_rok(self, rok: int):
        self.rok = rok
        self.tryb_widoku = "miesiace"
        self._rysuj_widok()


class OknoUtworu(ctk.CTkToplevel):
    """Nieblokujące okienko szczegółów utworu — pojawia się na wierzchu i nie chowa się od razu pod głównym oknem."""

    def __init__(self, master, utwor: StatystykiUtworu, offset_idx: int = 0):
        super().__init__(master)
        self.title(utwor.pelna_nazwa[:60])
        self.geometry(f"510x345+{140 + (offset_idx % 8) * 28}+{140 + (offset_idx % 8) * 28}")
        self.minsize(420, 285)

        self.lift()
        self.attributes("-topmost", True)
        self.after(150, lambda: self.attributes("-topmost", False) if self.winfo_exists() else None)

        self.grid_columnconfigure(0, weight=1)

        wiersz = 0
        godziny = utwor.lacznie_minut / 60.0
        pct_str = f"{utwor.sredni_procent:.1f}%" if utwor.sredni_procent is not None else "b.d."
        obecna_poz = format_pozycji(utwor.obecna_pozycja)

        ctk.CTkLabel(
            self,
            text=utwor.pelna_nazwa,
            font=ctk.CTkFont(size=16, weight="bold"),
            wraplength=470,
            justify="left",
        ).grid(row=wiersz, column=0, sticky="w", padx=18, pady=(16, 8))
        wiersz += 1

        ctk.CTkLabel(
            self,
            text=f"Aktualna pozycja: {obecna_poz}  (łącznie {utwor.lacznie_odtworzen} odtw.)",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=("#1F6AA5", "#4EA8FF"),
            wraplength=470,
            justify="left",
        ).grid(row=wiersz, column=0, sticky="w", padx=18, pady=4)
        wiersz += 1

        if utwor.najlepsza_pozycja is not None:
            szczyt_poz = format_pozycji(utwor.najlepsza_pozycja)
            szczyt_txt = (
                f"Najwyższa pozycja w rankingu: {szczyt_poz}  |  "
                f"Kiedy: {utwor.data_szczytu}  |  "
                f"Odtworzeń wtedy: {utwor.odtworzenia_na_szczycie}"
            )
        else:
            szczyt_txt = "Najwyższa pozycja w rankingu: brak danych"

        ctk.CTkLabel(
            self,
            text=szczyt_txt,
            font=ctk.CTkFont(size=13),
            wraplength=470,
            justify="left",
        ).grid(row=wiersz, column=0, sticky="w", padx=18, pady=4)
        wiersz += 1

        if utwor.dni_na_czele > 0:
            ctk.CTkLabel(
                self,
                text=f"Dni na 1. miejscu: {utwor.dni_na_czele}",
                font=ctk.CTkFont(size=13),
                wraplength=470,
                justify="left",
            ).grid(row=wiersz, column=0, sticky="w", padx=18, pady=4)
            wiersz += 1

        ctk.CTkLabel(
            self,
            text=(
                f"Łączny czas słuchania: {utwor.lacznie_minut:.1f} min ({godziny:.1f} h)\n"
                f"Średni % przesłuchania: {pct_str}"
            ),
            font=ctk.CTkFont(size=13),
            justify="left",
        ).grid(row=wiersz, column=0, sticky="w", padx=18, pady=4)
        wiersz += 1

        ctk.CTkLabel(
            self,
            text=(
                f"Pierwsze odtworzenie: {utwor.pierwsze_odtworzenie or '—'}   •   "
                f"Ostatnie: {utwor.ostatnie_odtworzenie or '—'}"
            ),
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
            wraplength=470,
            justify="left",
        ).grid(row=wiersz, column=0, sticky="w", padx=18, pady=(6, 14))


class PanelWyszukiwarki(ctk.CTkFrame):
    def __init__(
        self,
        master,
        utwory: list[StatystykiUtworu],
        on_wybierz_utwor,
        limit_podpowiedzi: int = LIMIT_PODPOWIEDZI,
        **kwargs,
    ):
        super().__init__(master, **kwargs)
        self.utwory = utwory
        self.on_wybierz_utwor = on_wybierz_utwor
        self.limit_podpowiedzi = limit_podpowiedzi

        self.aktualne_wyniki: list[StatystykiUtworu] = []
        self.przyciski_wynikow: list[ctk.CTkButton] = []
        self.zaznaczony_idx = 0
        self._przebudowa_w_toku = False

        self._zbuduj_ui()
        self.odswiez_wyniki(pokaz_wszystkie=False)

    def _zbuduj_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(
            self,
            text="Szukaj utworu lub artysty (bez polskich znaków, spacji i kropek)",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))

        wiersz_wejscia = ctk.CTkFrame(self, fg_color="transparent")
        wiersz_wejscia.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 6))
        wiersz_wejscia.grid_columnconfigure(0, weight=1)

        self.entry = ctk.CTkEntry(
            wiersz_wejscia,
            placeholder_text="np. stilldre, przyklad, houdini... (wpisz min. 2 znaki + ENTER dla wszystkich)",
            height=38,
            font=ctk.CTkFont(size=13),
        )
        self.entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.entry.bind("<KeyRelease>", self._on_key_release)
        self.entry.bind("<Return>", self._on_entry_enter)
        self.entry.bind("<Down>", self._on_przejdz_do_listy)

        ctk.CTkButton(
            wiersz_wejscia,
            text="Wyczyść",
            width=82,
            height=38,
            command=self.wyczysc,
        ).grid(row=0, column=1)

        self.lbl_status = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        )
        self.lbl_status.grid(row=2, column=0, sticky="w", padx=14, pady=(0, 4))

        self.lista_frame = ctk.CTkScrollableFrame(self, height=230)
        self.lista_frame.grid(row=3, column=0, sticky="nsew", padx=14, pady=(0, 12))
        self.lista_frame.grid_columnconfigure(0, weight=1)

    def _filtruj_utwory(self, norm: str) -> list[StatystykiUtworu]:
        if not norm:
            return []
        return [u for u in self.utwory if norm in u.znormalizowana]

    def odswiez_wyniki(self, pokaz_wszystkie: bool):
        if self._przebudowa_w_toku:
            return
        self._przebudowa_w_toku = True
        try:
            norm = normalizuj(self.entry.get())

            if not norm:
                self.aktualne_wyniki = []
                self.lbl_status.configure(text="Wpisz frazę w polu powyżej, aby zobaczyć pasujące utwory.")
            elif pokaz_wszystkie and len(norm) >= MIN_ZNAKOW_DO_PELNEJ_LISTY:
                self.aktualne_wyniki = self._filtruj_utwory(norm)
                self.lbl_status.configure(
                    text=f"Wszystkie pasujące utwory: {len(self.aktualne_wyniki)} (od najpopularniejszego)"
                )
            else:
                pasujace = self._filtruj_utwory(norm)
                self.aktualne_wyniki = pasujace[: self.limit_podpowiedzi]
                dodatkowe = max(0, len(pasujace) - len(self.aktualne_wyniki))
                if dodatkowe > 0 and len(norm) >= MIN_ZNAKOW_DO_PELNEJ_LISTY:
                    dopisek = f" — wciśnij ENTER, aby rozwinąć wszystkie ({len(pasujace)})"
                elif dodatkowe > 0:
                    dopisek = f" (wpisz jeszcze znak, aby rozwinąć pełną listę: {len(pasujace)})"
                else:
                    dopisek = ""
                self.lbl_status.configure(text=f"Top {len(self.aktualne_wyniki)} pasujących{dopisek}")

            self.zaznaczony_idx = 0
            self._przerysuj_liste()
        finally:
            self._przebudowa_w_toku = False

    def _przerysuj_liste(self):
        for child in self.lista_frame.winfo_children():
            child.destroy()
        self.przyciski_wynikow.clear()

        if not self.aktualne_wyniki:
            komunikat = (
                "Pole wyszukiwania jest puste — nic nie jest rozwijane."
                if not normalizuj(self.entry.get())
                else "Brak utworów pasujących do wyszukiwania."
            )
            ctk.CTkLabel(self.lista_frame, text=komunikat, text_color=("gray40", "gray65")).grid(
                row=0, column=0, sticky="w", padx=6, pady=8
            )
            return

        for idx, utwor in enumerate(self.aktualne_wyniki):
            pct_str = f"{utwor.sredni_procent:.0f}%" if utwor.sredni_procent is not None else "b.d."
            poz_txt = format_pozycji(utwor.obecna_pozycja, poza_tekst="—")
            tekst = (
                f"{idx + 1}.  {utwor.pelna_nazwa}   —   "
                f"{utwor.lacznie_odtworzen} odtw.  |  poz. {poz_txt}  |  {utwor.lacznie_minut:.1f} min  |  śr. {pct_str}"
            )
            btn = ctk.CTkButton(
                self.lista_frame,
                text=tekst,
                anchor="w",
                height=34,
                font=ctk.CTkFont(size=13),
                fg_color=("gray85", "gray22"),
                hover_color=("gray75", "gray30"),
                text_color=("black", "white"),
                command=lambda u=utwor: self.on_wybierz_utwor(u),
            )
            btn.grid(row=idx, column=0, sticky="ew", padx=2, pady=2)
            btn.bind("<Up>", lambda e, i=idx: self._nawiguj(i - 1))
            btn.bind("<Down>", lambda e, i=idx: self._nawiguj(i + 1))
            btn.bind("<Return>", lambda e, u=utwor: self.on_wybierz_utwor(u))
            self.przyciski_wynikow.append(btn)

        self._podswietl_zaznaczony()

    def _podswietl_zaznaczony(self):
        for i, btn in enumerate(self.przyciski_wynikow):
            btn.configure(border_width=2 if i == self.zaznaczony_idx else 0, border_color="#3B8ED0")

    def _nawiguj(self, nowy_idx: int):
        if not self.przyciski_wynikow:
            return
        if nowy_idx < 0:
            self.entry.focus_set()
            return
        nowy_idx = min(nowy_idx, len(self.przyciski_wynikow) - 1)
        self.zaznaczony_idx = nowy_idx
        self._podswietl_zaznaczony()
        self.przyciski_wynikow[nowy_idx].focus_set()
        return "break"

    def _on_key_release(self, event):
        if event.keysym in ("Return", "KP_Enter", "Up", "Down", "Escape"):
            return
        self.odswiez_wyniki(pokaz_wszystkie=False)

    def _on_entry_enter(self, event):
        norm = normalizuj(self.entry.get())
        if len(norm) < MIN_ZNAKOW_DO_PELNEJ_LISTY:
            return "break"
        self.odswiez_wyniki(pokaz_wszystkie=True)
        return "break"

    def _on_przejdz_do_listy(self, event):
        if self.przyciski_wynikow:
            self.zaznaczony_idx = 0
            self._podswietl_zaznaczony()
            self.przyciski_wynikow[0].focus_set()
        return "break"

    def wyczysc(self):
        self.entry.delete(0, "end")
        self.odswiez_wyniki(pokaz_wszystkie=False)
        self.entry.focus_set()


class ZakladkaRankingUtworow(ctk.CTkFrame):
    """Ranking utworów z wyborem daty, wspólnymi numerami miejsc przy remisach oraz TOP 10/50/100/1000."""

    def __init__(self, master, dane: DaneBazy, on_wybierz_utwor, **kwargs):
        super().__init__(master, **kwargs)
        self.dane = dane
        self.on_wybierz_utwor = on_wybierz_utwor
        self.limit_var = ctk.StringVar(value="10")

        dt_max = datetime.strptime(dane.max_data_str, "%Y-%m-%d")
        self.dzien_var = ctk.StringVar(value=f"{dt_max.day:02d}")
        self.miesiac_var = ctk.StringVar(value=f"{dt_max.month:02d}")
        self.rok_var = ctk.StringVar(value=f"{dt_max.year:04d}")

        self._cache_dat: dict[str, list[WpisRankinguNaDate]] = {}
        self._after_id: str | None = None

        self._zbuduj_ui()
        self.odswiez_liste()

    def _zbuduj_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        pasek_daty = ctk.CTkFrame(self)
        pasek_daty.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))

        ctk.CTkLabel(
            pasek_daty,
            text="Data rankingu:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(side="left", padx=(10, 6), pady=8)

        ctk.CTkButton(pasek_daty, text="-30d", width=48, command=lambda: self._przesun_dni(-30)).pack(
            side="left", padx=2
        )

        self.entry_dzien = ctk.CTkEntry(pasek_daty, textvariable=self.dzien_var, width=42, justify="center")
        self.entry_dzien.pack(side="left", padx=(4, 1))
        ctk.CTkLabel(pasek_daty, text="/", width=8).pack(side="left")

        self.entry_miesiac = ctk.CTkEntry(pasek_daty, textvariable=self.miesiac_var, width=42, justify="center")
        self.entry_miesiac.pack(side="left", padx=1)
        ctk.CTkLabel(pasek_daty, text="/", width=8).pack(side="left")

        self.entry_rok = ctk.CTkEntry(pasek_daty, textvariable=self.rok_var, width=62, justify="center")
        self.entry_rok.pack(side="left", padx=(1, 4))

        for widget in (self.entry_dzien, self.entry_miesiac, self.entry_rok):
            widget.bind("<KeyRelease>", self._on_zmiana_daty_opozniona)
            widget.bind("<Return>", lambda e: self.odswiez_liste())

        ctk.CTkButton(pasek_daty, text="+30d", width=48, command=lambda: self._przesun_dni(30)).pack(
            side="left", padx=2
        )

        ctk.CTkButton(pasek_daty, text="Wybierz datę", width=98, command=self._otworz_kalendarz).pack(
            side="left", padx=(6, 2)
        )

        ctk.CTkButton(pasek_daty, text="Najnowsza", width=90, command=self._ustaw_najnowsza).pack(
            side="left", padx=(2, 6)
        )

        ctk.CTkLabel(
            pasek_daty,
            text=f"({self.dane.min_data_str} – {self.dane.max_data_str})",
            font=ctk.CTkFont(size=11),
            text_color=("gray35", "gray70"),
        ).pack(side="left", padx=4)

        pasek_limit = ctk.CTkFrame(self, fg_color="transparent")
        pasek_limit.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 4))

        ctk.CTkLabel(
            pasek_limit,
            text="Pokaż TOP:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(side="left", padx=(0, 8))

        for opcja in ("10", "50", "100", "1000"):
            ctk.CTkRadioButton(
                pasek_limit,
                text=opcja,
                variable=self.limit_var,
                value=opcja,
                command=self.odswiez_liste,
            ).pack(side="left", padx=6)

        self.lbl_uwaga = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(size=12),
            text_color=("#B45309", "#FBBF24"),
        )
        self.lbl_uwaga.grid(row=2, column=0, sticky="w", padx=12, pady=(0, 4))

        self.scroll = ctk.CTkScrollableFrame(self)
        self.scroll.grid(row=3, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.scroll.grid_columnconfigure(0, weight=1)

    def _ustaw_pola_z_dt(self, dt: datetime):
        self.dzien_var.set(f"{dt.day:02d}")
        self.miesiac_var.set(f"{dt.month:02d}")
        self.rok_var.set(f"{dt.year:04d}")

    def _pobierz_i_dopasuj_dt(self) -> datetime:
        min_dt = datetime.strptime(self.dane.min_data_str, "%Y-%m-%d")
        max_dt = datetime.strptime(self.dane.max_data_str, "%Y-%m-%d")
        try:
            d = int(self.dzien_var.get().strip())
            m = int(self.miesiac_var.get().strip())
            r = int(self.rok_var.get().strip())
            dt = datetime(r, m, d)
        except ValueError:
            return max_dt
        return max(min_dt, min(max_dt, dt))

    def _przesun_dni(self, delta_dni: int):
        dt = self._pobierz_i_dopasuj_dt() + timedelta(days=delta_dni)
        min_dt = datetime.strptime(self.dane.min_data_str, "%Y-%m-%d")
        max_dt = datetime.strptime(self.dane.max_data_str, "%Y-%m-%d")
        dt = max(min_dt, min(max_dt, dt))
        self._ustaw_pola_z_dt(dt)
        self.odswiez_liste()

    def _ustaw_najnowsza(self):
        dt_max = datetime.strptime(self.dane.max_data_str, "%Y-%m-%d")
        self._ustaw_pola_z_dt(dt_max)
        self.odswiez_liste()

    def _otworz_kalendarz(self):
        min_dt = datetime.strptime(self.dane.min_data_str, "%Y-%m-%d")
        max_dt = datetime.strptime(self.dane.max_data_str, "%Y-%m-%d")
        start_dt = self._pobierz_i_dopasuj_dt()
        OknoKalendarza(
            self,
            start_dt=start_dt,
            min_dt=min_dt,
            max_dt=max_dt,
            on_wybierz_date=self._na_wybor_z_kalendarza,
        )

    def _na_wybor_z_kalendarza(self, dt: datetime):
        self._ustaw_pola_z_dt(dt)
        self.odswiez_liste()

    def _on_zmiana_daty_opozniona(self, event):
        if len(self.rok_var.get().strip()) < 4:
            return
        if self._after_id is not None:
            self.after_cancel(self._after_id)
        self._after_id = self.after(200, self.odswiez_liste)

    def _pobierz_ranking_z_cache(self, data_str: str) -> list[WpisRankinguNaDate]:
        if data_str not in self._cache_dat:
            self._cache_dat[data_str] = policz_ranking_na_dzien(self.dane, data_str)
        return self._cache_dat[data_str]

    def odswiez_liste(self):
        self._after_id = None
        limit = int(self.limit_var.get())
        dt = self._pobierz_i_dopasuj_dt()
        data_str = dt.strftime("%Y-%m-%d")

        if limit >= 1000:
            self.lbl_uwaga.configure(
                text="Tryb 1000 (na własną odpowiedzialność): tworzenie 1000 wierszy w UI może chwilę zająć."
            )
        else:
            self.lbl_uwaga.configure(text="")

        for child in self.scroll.winfo_children():
            child.destroy()

        wpisy = self._pobierz_ranking_z_cache(data_str)

        for idx, wpis in enumerate(wpisy[:limit]):
            poz_etykieta = format_pozycji(wpis.pozycja)
            tekst = f"{poz_etykieta:<6s} {wpis.utwor.pelna_nazwa}  —  {wpis.odtworzenia_na_dzien} odtw."
            btn = ctk.CTkButton(
                self.scroll,
                text=tekst,
                anchor="w",
                height=32,
                fg_color=("gray85", "gray22"),
                hover_color=("gray75", "gray30"),
                text_color=("black", "white"),
                command=lambda u=wpis.utwor: self.on_wybierz_utwor(u),
            )
            btn.grid(row=idx, column=0, sticky="ew", padx=2, pady=2)


class ZakladkaTopCzas(ctk.CTkFrame):
    def __init__(
        self,
        master,
        wiersze: list[tuple[str, float, StatystykiUtworu | None]],
        etykieta_tytulu: str,
        on_wybierz_utwor=None,
        **kwargs,
    ):
        super().__init__(master, **kwargs)
        self.wiersze = wiersze
        self.etykieta_tytulu = etykieta_tytulu
        self.on_wybierz_utwor = on_wybierz_utwor
        self.limit_var = ctk.StringVar(value="10")
        self._zbuduj_ui()
        self.odswiez_liste()

    def _zbuduj_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        pasek = ctk.CTkFrame(self, fg_color="transparent")
        pasek.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))

        ctk.CTkLabel(
            pasek,
            text=f"{self.etykieta_tytulu} — pokaż TOP:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(side="left", padx=(0, 8))

        for opcja in ("10", "50", "100"):
            ctk.CTkRadioButton(
                pasek,
                text=opcja,
                variable=self.limit_var,
                value=opcja,
                command=self.odswiez_liste,
            ).pack(side="left", padx=6)

        self.scroll = ctk.CTkScrollableFrame(self)
        self.scroll.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.scroll.grid_columnconfigure(0, weight=1)

    def odswiez_liste(self):
        limit = int(self.limit_var.get())
        for child in self.scroll.winfo_children():
            child.destroy()

        for idx, (nazwa, minuty, utwor_obj) in enumerate(self.wiersze[:limit], start=1):
            godziny = minuty / 60.0
            tekst = f"#{idx:<3d} {nazwa}  —  {minuty:.1f} min ({godziny:.1f} h)"

            if utwor_obj is not None and self.on_wybierz_utwor is not None:
                widget = ctk.CTkButton(
                    self.scroll,
                    text=tekst,
                    anchor="w",
                    height=32,
                    fg_color=("gray85", "gray22"),
                    hover_color=("gray75", "gray30"),
                    text_color=("black", "white"),
                    command=lambda u=utwor_obj: self.on_wybierz_utwor(u),
                )
            else:
                widget = ctk.CTkLabel(
                    self.scroll,
                    text=tekst,
                    anchor="w",
                    font=ctk.CTkFont(size=13),
                )
            widget.grid(row=idx - 1, column=0, sticky="ew", padx=4, pady=2)


class ZakladkaTopDniNaCzele(ctk.CTkFrame):
    """Ranking utworów wg łącznej liczby dni na 1. miejscu."""

    def __init__(self, master, utwory: list[StatystykiUtworu], on_wybierz_utwor, **kwargs):
        super().__init__(master, **kwargs)
        self.utwory_liderzy = [u for u in utwory if u.dni_na_czele > 0]
        self.on_wybierz_utwor = on_wybierz_utwor
        self.limit_var = ctk.StringVar(value="10")
        self._zbuduj_ui()
        self.odswiez_liste()

    def _zbuduj_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        pasek = ctk.CTkFrame(self, fg_color="transparent")
        pasek.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))

        ctk.CTkLabel(
            pasek,
            text="Najwięcej dni na 1. miejscu — pokaż TOP:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(side="left", padx=(0, 8))

        for opcja in ("10", "50", "100"):
            ctk.CTkRadioButton(
                pasek,
                text=opcja,
                variable=self.limit_var,
                value=opcja,
                command=self.odswiez_liste,
            ).pack(side="left", padx=6)

        self.scroll = ctk.CTkScrollableFrame(self)
        self.scroll.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.scroll.grid_columnconfigure(0, weight=1)

    def odswiez_liste(self):
        limit = int(self.limit_var.get())
        for child in self.scroll.winfo_children():
            child.destroy()

        if not self.utwory_liderzy:
            ctk.CTkLabel(
                self.scroll,
                text="Brak utworów z dniami na 1. miejscu.",
                text_color=("gray40", "gray65"),
            ).grid(row=0, column=0, sticky="w", padx=6, pady=8)
            return

        for idx, utwor in enumerate(self.utwory_liderzy[:limit], start=1):
            dni = utwor.dni_na_czele
            slowo_dni = "dzień" if dni == 1 else "dni"
            tekst = f"#{idx:<3d} {utwor.pelna_nazwa}  —  {dni} {slowo_dni}"
            btn = ctk.CTkButton(
                self.scroll,
                text=tekst,
                anchor="w",
                height=32,
                fg_color=("gray85", "gray22"),
                hover_color=("gray75", "gray30"),
                text_color=("black", "white"),
                command=lambda u=utwor: self.on_wybierz_utwor(u),
            )
            btn.grid(row=idx - 1, column=0, sticky="ew", padx=2, pady=2)


class OknoPotwierdzeniaTimelapse(ctk.CTkToplevel):
    """Okno potwierdzenia przed uruchomieniem generowania pliku MP4."""

    def __init__(self, master, opis: str, plik_wyjsciowy: str, on_potwierdz):
        super().__init__(master)
        self.title("Potwierdzenie generowania")
        self.geometry("470x225")
        self.resizable(False, False)
        self.lift()
        self.attributes("-topmost", True)
        self.after(150, lambda: self.attributes("-topmost", False) if self.winfo_exists() else None)
        self.grab_set()
        self.on_potwierdz = on_potwierdz

        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self,
            text="Wygenerować plik wideo MP4?",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=18, pady=(16, 6))

        ctk.CTkLabel(
            self,
            text=(
                f"{opis}\n"
                f"Plik zapisze się na komputerze jako:\n{os.path.abspath(plik_wyjsciowy)}\n\n"
                "Generowanie może zająć trochę czasu — potwierdź, aby rozpocząć."
            ),
            font=ctk.CTkFont(size=12),
            wraplength=430,
            justify="left",
        ).grid(row=1, column=0, sticky="w", padx=18, pady=4)

        pasek_btn = ctk.CTkFrame(self, fg_color="transparent")
        pasek_btn.grid(row=2, column=0, sticky="e", padx=18, pady=(12, 14))

        ctk.CTkButton(pasek_btn, text="Anuluj", width=90, fg_color="gray35", command=self.destroy).pack(
            side="left", padx=6
        )
        ctk.CTkButton(pasek_btn, text="Tak, generuj MP4", width=130, command=self._start).pack(
            side="left", padx=6
        )

    def _start(self):
        self.destroy()
        self.on_potwierdz()


class ZakladkaTimelapse(ctk.CTkFrame):
    """Generowanie timelapse'a (paskowego, liniowego lub dni na 1. miejscu) w 4 wariantach."""

    def __init__(self, master, dane: DaneBazy, **kwargs):
        super().__init__(master, **kwargs)
        self.dane = dane
        self.styl_var = ctk.StringVar(value="paski")
        self.wariant_var = ctk.StringVar(value="14d_1m")
        self.plik_var = ctk.StringVar(value=WARIANTY_TIMELAPSE["14d_1m"]["nazwa_paski"])
        self._w_trakcie = False

        self.styl_var.trace_add("write", self._odswiez_wybor_wariantu)
        self.wariant_var.trace_add("write", self._odswiez_wybor_wariantu)
        self._zbuduj_ui()

    def _pobierz_cfg_wariantu(self) -> dict:
        return WARIANTY_TIMELAPSE.get(self.wariant_var.get(), WARIANTY_TIMELAPSE["14d_1m"])

    def _odswiez_wybor_wariantu(self, *_):
        cfg = self._pobierz_cfg_wariantu()
        if hasattr(self, "lbl_opis_wariantu"):
            self.lbl_opis_wariantu.configure(text=cfg["opis"])
        if hasattr(self, "plik_var"):
            styl = self.styl_var.get()
            if styl == "paski":
                klucz_nazwy = "nazwa_paski"
            elif styl == "linie":
                klucz_nazwy = "nazwa_linie"
            else:
                klucz_nazwy = "nazwa_liderzy"
            self.plik_var.set(cfg[klucz_nazwy])

    def _zbuduj_ui(self):
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self,
            text="Timelapse — zapis bezpośrednio do pliku MP4 na komputerze",
            font=ctk.CTkFont(size=15, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 6))

        ramka_styl = ctk.CTkFrame(self)
        ramka_styl.grid(row=1, column=0, sticky="ew", padx=16, pady=4)

        ctk.CTkLabel(ramka_styl, text="Typ wykresu:", font=ctk.CTkFont(size=13, weight="bold")).pack(
            side="left", padx=(12, 10), pady=8
        )
        ctk.CTkRadioButton(
            ramka_styl, text="Paskowy (słupkowy)", variable=self.styl_var, value="paski"
        ).pack(side="left", padx=8)
        ctk.CTkRadioButton(
            ramka_styl, text="Liniowy", variable=self.styl_var, value="linie"
        ).pack(side="left", padx=8)
        ctk.CTkRadioButton(
            ramka_styl, text="Dni na 1. miejscu", variable=self.styl_var, value="liderzy"
        ).pack(side="left", padx=8)

        ramka_warianty = ctk.CTkFrame(self)
        ramka_warianty.grid(row=2, column=0, sticky="ew", padx=16, pady=4)
        ramka_warianty.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            ramka_warianty,
            text="Wybierz wersję czasową:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(8, 4))

        siatka_w = ctk.CTkFrame(ramka_warianty, fg_color="transparent")
        siatka_w.grid(row=1, column=0, sticky="ew", padx=12, pady=2)

        for idx, (kod, cfg) in enumerate(WARIANTY_TIMELAPSE.items()):
            r = idx // 2
            c = idx % 2
            ctk.CTkRadioButton(
                siatka_w,
                text=cfg["etykieta"],
                variable=self.wariant_var,
                value=kod,
            ).grid(row=r, column=c, sticky="w", padx=(0, 28), pady=4)

        self.lbl_opis_wariantu = ctk.CTkLabel(
            ramka_warianty,
            text=self._pobierz_cfg_wariantu()["opis"],
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray75"),
            wraplength=840,
            justify="left",
        )
        self.lbl_opis_wariantu.grid(row=2, column=0, sticky="w", padx=12, pady=(4, 10))

        ramka_plik = ctk.CTkFrame(self)
        ramka_plik.grid(row=3, column=0, sticky="ew", padx=16, pady=4)
        ramka_plik.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(ramka_plik, text="Plik MP4:", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=0, column=0, padx=(12, 8), pady=8
        )
        self.entry_plik = ctk.CTkEntry(ramka_plik, textvariable=self.plik_var)
        self.entry_plik.grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=8)

        self.btn_generuj = ctk.CTkButton(
            self,
            text="Generuj MP4",
            height=38,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._popros_o_potwierdzenie,
        )
        self.btn_generuj.grid(row=4, column=0, sticky="w", padx=16, pady=(10, 6))

        self.progress = ctk.CTkProgressBar(self)
        self.progress.grid(row=5, column=0, sticky="ew", padx=16, pady=(2, 6))
        self.progress.set(0.0)

        self.lbl_status = ctk.CTkLabel(
            self,
            text="Gotowy. Po potwierdzeniu plik MP4 zostanie pobrany/zapisany bezpośrednio na komputerze.",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
            wraplength=860,
            justify="left",
        )
        self.lbl_status.grid(row=6, column=0, sticky="w", padx=16, pady=(0, 10))

    def _popros_o_potwierdzenie(self):
        if self._w_trakcie:
            return
        cfg = self._pobierz_cfg_wariantu()
        styl = self.styl_var.get()
        styl_opis = {
            "paski": "paskowy",
            "linie": "liniowy",
            "liderzy": "dni na 1. miejscu",
        }.get(styl, styl)
        nazwa = self.plik_var.get().strip() or "spotify_timelapse.mp4"
        if not nazwa.lower().endswith(".mp4"):
            nazwa += ".mp4"
            self.plik_var.set(nazwa)

        OknoPotwierdzeniaTimelapse(
            self,
            opis=f"Wykres: {styl_opis}  |  Wariant: {cfg['etykieta']}",
            plik_wyjsciowy=nazwa,
            on_potwierdz=self._uruchom_w_tle,
        )

    def _uruchom_w_tle(self):
        self._w_trakcie = True
        self.btn_generuj.configure(state="disabled", text="Generuję...")
        self.progress.set(0.02)
        self.lbl_status.configure(
            text="Trwa przygotowywanie klatek i renderowanie MP4...",
            text_color=("gray35", "gray70"),
        )

        tryb = self.styl_var.get()
        cfg = self._pobierz_cfg_wariantu()
        wyjscie = self.plik_var.get().strip() or "spotify_timelapse.mp4"

        def worker():
            try:
                renderuj_timelapse_mp4(
                    dane=self.dane,
                    tryb=tryb,
                    krok_dni=cfg["krok_dni"],
                    klatek_na_krok=cfg["klatek_na_krok"],
                    fps=cfg["fps"],
                    wyjscie=wyjscie,
                    on_postep=lambda p: self.after(0, lambda val=p: self.progress.set(val)),
                )
                pelna_sciezka = os.path.abspath(wyjscie)
                self.after(0, lambda sc=pelna_sciezka: self._zakonczono_sukcesem(sc))
            except Exception as exc:
                self.after(0, lambda err=str(exc): self._zakonczono_bledem(err))

        threading.Thread(target=worker, daemon=True).start()

    def _zakonczono_sukcesem(self, pelna_sciezka: str):
        self._w_trakcie = False
        self.progress.set(1.0)
        self.btn_generuj.configure(state="normal", text="Generuj MP4")
        self.lbl_status.configure(
            text=f"✅ Zapisano plik MP4 na komputerze: {pelna_sciezka}",
            text_color=("#15803D", "#4ADE80"),
        )

    def _zakonczono_bledem(self, err: str):
        self._w_trakcie = False
        self.btn_generuj.configure(state="normal", text="Generuj MP4")
        self.lbl_status.configure(
            text=f"❌ Błąd podczas generowania MP4: {err}",
            text_color=("#B91C1C", "#F87171"),
        )


class AplikacjaSpotify(ctk.CTk):
    def __init__(self, dane: DaneBazy):
        super().__init__()
        self.title("Spotify — Eksplorator Statystyk i Rankingu")
        self.geometry("960x700")
        self.minsize(760, 560)

        self.dane = dane
        self.otwarte_okna: list[OknoUtworu] = []
        self._licznik_okien = 0

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.zakladki = ctk.CTkTabview(self)
        self.zakladki.grid(row=0, column=0, sticky="nsew", padx=14, pady=14)

        tab_top_utwory = self.zakladki.add("Top utwory")
        tab_utwory_czas = self.zakladki.add("Top utwory (czas)")
        tab_artysci = self.zakladki.add("Top wykonawcy (czas)")
        tab_dni_na_1 = self.zakladki.add("Najwięcej dni na 1")
        tab_szukaj = self.zakladki.add("Wyszukiwarka")
        tab_timelapse = self.zakladki.add("Timelapse")
        self.zakladki.set("Top utwory")

        # 1. Top utwory
        tab_top_utwory.grid_columnconfigure(0, weight=1)
        tab_top_utwory.grid_rowconfigure(0, weight=1)
        self.ranking_utworow = ZakladkaRankingUtworow(
            tab_top_utwory,
            dane=dane,
            on_wybierz_utwor=self.otworz_okno_utworu,
        )
        self.ranking_utworow.grid(row=0, column=0, sticky="nsew")

        # 2. Top utwory (czas)
        tab_utwory_czas.grid_columnconfigure(0, weight=1)
        tab_utwory_czas.grid_rowconfigure(0, weight=1)
        utwory_wg_czasu = sorted(
            dane.utwory,
            key=lambda u: (-u.lacznie_minut, dane.kiedy_osiagnieto.get(u.klucz, 10**12)),
        )
        wiersze_utworow_czas = [(u.pelna_nazwa, u.lacznie_minut, u) for u in utwory_wg_czasu]
        self.top_utwory_czas = ZakladkaTopCzas(
            tab_utwory_czas,
            wiersze=wiersze_utworow_czas,
            etykieta_tytulu="Top utwory wg czasu słuchania",
            on_wybierz_utwor=self.otworz_okno_utworu,
        )
        self.top_utwory_czas.grid(row=0, column=0, sticky="nsew")

        # 3. Top wykonawcy (czas)
        tab_artysci.grid_columnconfigure(0, weight=1)
        tab_artysci.grid_rowconfigure(0, weight=1)
        wiersze_artystow = [(a.artysta, a.lacznie_minut, None) for a in dane.artysci]
        self.top_artysci = ZakladkaTopCzas(
            tab_artysci,
            wiersze=wiersze_artystow,
            etykieta_tytulu="Top wykonawcy wg czasu słuchania",
        )
        self.top_artysci.grid(row=0, column=0, sticky="nsew")

        # 4. Najwięcej dni na 1
        tab_dni_na_1.grid_columnconfigure(0, weight=1)
        tab_dni_na_1.grid_rowconfigure(0, weight=1)
        utwory_wg_dni_lidera = sorted(
            dane.utwory,
            key=lambda u: (-u.dni_na_czele, -u.lacznie_odtworzen, dane.kiedy_osiagnieto.get(u.klucz, 10**12)),
        )
        self.top_dni_na_1 = ZakladkaTopDniNaCzele(
            tab_dni_na_1,
            utwory=utwory_wg_dni_lidera,
            on_wybierz_utwor=self.otworz_okno_utworu,
        )
        self.top_dni_na_1.grid(row=0, column=0, sticky="nsew")

        # 5. Wyszukiwarka
        tab_szukaj.grid_columnconfigure(0, weight=1)
        tab_szukaj.grid_rowconfigure(0, weight=1)
        self.wyszukiwarka = PanelWyszukiwarki(
            tab_szukaj,
            utwory=dane.utwory,
            on_wybierz_utwor=self.otworz_okno_utworu,
            limit_podpowiedzi=LIMIT_PODPOWIEDZI,
        )
        self.wyszukiwarka.grid(row=0, column=0, sticky="nsew", pady=4)

        # 6. Timelapse
        tab_timelapse.grid_columnconfigure(0, weight=1)
        tab_timelapse.grid_rowconfigure(0, weight=1)
        self.generator_timelapse = ZakladkaTimelapse(tab_timelapse, dane=dane)
        self.generator_timelapse.grid(row=0, column=0, sticky="nsew")

    def otworz_okno_utworu(self, utwor: StatystykiUtworu):
        self.otwarte_okna = [w for w in self.otwarte_okna if w.winfo_exists()]
        okno = OknoUtworu(self, utwor=utwor, offset_idx=self._licznik_okien)
        self._licznik_okien += 1
        self.otwarte_okna.append(okno)


def main():
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")

    dane = wczytaj_dane(PLIK_BAZY, DATA_START)
    app = AplikacjaSpotify(dane)
    app.mainloop()


if __name__ == "__main__":
    main()
