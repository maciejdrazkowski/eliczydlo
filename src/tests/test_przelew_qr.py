"""Kod QR przelewu (standard ZBP 2D) — format ciągu, obraz PNG i usługa
zapisu pliku dla zobowiązań kroku 6 (Płatności).

Oczekiwane napisy ZBP liczone RĘCZNIE z §2.3 rekomendacji Związku Banków
Polskich (grudzień 2013, wersja 1.0), nie przez wołanie testowanej
funkcji drugi raz. Odczyt PNG przechodzi przez prawdziwy dekoder kodów QR
(OpenCV — ta sama zależność w `requirements.lock`), żeby test potwierdzał
to, co odczyta aplikacja banku, a nie tylko to, co zapisano w bajtach.
Numery rachunków w testach są fikcyjne, ale mają POPRAWNĄ sumę kontrolną
ISO 7064 (reguła 1 AGENTS.md), bo moduł odmawia numerów z błędną
kontrolną."""

from __future__ import annotations

import dataclasses
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import cv2
import numpy as np
import pytest

from eliczydlo.bledy import KonfiguracjaError, PodatkiError
from eliczydlo.core import config as core_config, db
from eliczydlo.podatki import mikrorachunek, przelew_qr, wplaty
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import kontekst_testowy, NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow

OKRES = "2026-08"
DZISIAJ = date(2026, 9, 1)

#: Mikrorachunek podatkowy NIP_TESTOWY — NRB (26 cyfr, bez `PL`),
#: pochodzący z `podatki.mikrorachunek`, zweryfikowanego na żywo
#: generatorze MF (patrz docstring tamtego modułu).
MIKRORACHUNEK = mikrorachunek.numer(NIP_TESTOWY)[2:]

#: Fikcyjny rachunek składkowy ZUS: NRB mikrorachunku NIP 1111111111
#: (`PL74 1010 0071 2222 1111 1111 1100`, stała regresyjna
#: `test_podatki_mikrorachunek.py`) — poprawna suma kontrolna, do testu
#: pola configu, nie do niczego księgowego.
RACHUNEK_ZUS = mikrorachunek.numer("1111111111")[2:]

#: Tytuły pola 11 liczone RĘCZNIE z rozporządzenia MF (Dz.U. 2026 poz. 537,
#: pole 11: okres bez znaków rozdzielających, `RRMMM` dla miesiąca, `RRKk` dla
#: kwartału), w tym samym układzie co krok 6 (`symbol okres / NIP nip`). Nie
#: wołają testowanej funkcji, więc zmiana formatu w kodzie je przewróci.
TYTUL_VAT_MIESIAC = f"JPK-V7M 26M08 / NIP {NIP_TESTOWY}"
TYTUL_VAT_KWARTAL = f"JPK-V7K 26K03 / NIP {NIP_TESTOWY}"
TYTUL_ZDROWOTNA_SKROCONY = f"DRA 26M08 / NIP {NIP_TESTOWY}"


def _config(
    tmp_path: Path,
    *,
    rachunek_zus: str | None = None,
    kod_urzedu_skarbowego: str = "0202",
) -> tuple[core_config.Konfiguracja, sqlite3.Connection]:
    """Ta sama konstrukcja co `test_uslugi_rozliczenie_procesy.py::cfg_conn`
    (config.toml wczytany przez `core.config.wczytaj`), plus sekcja [zus],
    którą ten moduł jest jedynym czytelnikiem."""
    (tmp_path / "dane").mkdir(parents=True)
    sekcja_zus = (
        "" if rachunek_zus is None else f'\n[zus]\nrachunek_skladkowy = "{rachunek_zus}"\n'
    )
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\nstatus_vat = 'czynny'\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        f'[jpk]\nkod_urzedu_skarbowego = "{kod_urzedu_skarbowego}"\n'
        f"{sekcja_zus}",
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    zasiej_zbieg_tytulow(conn)
    oznacz_podmiot(conn)
    return cfg, conn


def _zasiej_profil_miesieczny(conn) -> None:
    """Profil czynny MIESIĘCZNY od początku działalności. Kwota VAT za miesiąc liczy się
    tylko przy znanej metodzie (tri-stan `jpk_kwartalny`), więc test seje metodę z
    jawną częstotliwością zamiast zakładać ją po cichu. Konwencja jak w
    `test_uslugi_rozliczenie_procesy.py::_zasiej_podmiot`."""
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        # Dokładna forma z wykazu XSD dla kodu 0202 (wielkimi literami). Profil
        # ma pierwszeństwo przed wykazem, a odbiorca QR bierze pierwsze 20 znaków
        # nazwy na granicy wyrazu, więc tekst ma być ten sam co w wykazie.
        nazwa_urzedu="URZĄD SKARBOWY W BOLESŁAWCU",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _zasiej_vat(cfg, conn, *, z_profilem: bool = True) -> None:
    """Faktura sprzedaży 1000 netto / 230 VAT w `2026-08`, zasila rejestr
    VAT — ten sam zasiew, co `test_uslugi_rozliczenie_procesy.py`
    (P_51 do zapłaty = 230,00 zł)."""
    from eliczydlo.rejestr_vat import model as rv
    from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

    oznacz_podmiot(conn)
    if z_profilem:
        _zasiej_profil_miesieczny(conn)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)


# --- format: ciąg ZBP 2D (§2.3) --------------------------------------


def test_lancuch_vat_policzony_recznie():
    """Ręczne złożenie pól §2.3 dla VAT za `2026-08`: pole 1 puste
    (odchylenie opisane w docstringu modułu), `PL`, mikrorachunek bez
    `PL`, 230,00 zł = 23000 groszy z zerami wiodącymi do 6 cyfr, nazwa
    urzędu ucięta na granicy wyrazu do 20 znaków, tytuł, trzy puste
    pola rezerwy."""
    lancuch = przelew_qr.lancuch(
        rachunek=MIKRORACHUNEK,
        kwota=Decimal("230.00"),
        nazwa_odbiorcy="URZĄD SKARBOWY W BOLESŁAWCU",
        tytul=TYTUL_VAT_MIESIAC,
    )
    assert lancuch == (
        "|PL|79101000712222112200301700|023000|URZĄD SKARBOWY W"
        "|JPK-V7M 26M08 / NIP 1122003017|||"
    )


def test_lancuch_zdrowotna_policzony_recznie():
    """Składka zdrowotna: rachunek składkowy ZUS z configu, kwota
    minimum składki 432,54 zł = 43254 groszy, nazwa ZUS ucięta do 20
    znaków (pełna ma 31), tytuł w tym samym układzie co krok 6 (`symbol
    RRMMM / NIP nip`). Pełny tytuł składki w kroku 6 ma 43 znaki, więc
    QR niesie tylko symbol i okres, a limit pola 11 to 32."""
    lancuch = przelew_qr.lancuch(
        rachunek=RACHUNEK_ZUS,
        kwota=Decimal("432.54"),
        nazwa_odbiorcy="Zakład Ubezpieczeń Społecznych",
        tytul=TYTUL_ZDROWOTNA_SKROCONY,
    )
    assert lancuch == (
        "|PL|74101000712222111111111100|043254|Zakład Ubezpieczeń"
        "|DRA 26M08 / NIP 1122003017|||"
    )


def test_kwota_ponad_6_cyfr_zerami_wiodacymi_zgodnie_z_rekomendacja():
    """§2.3, pole 7: „pole może zawierać więcej niż 6 cyfr" — kwota
    123 456,78 zł idzie jako 12345678, bez obcinania i bez błędu."""
    lancuch = przelew_qr.lancuch(
        rachunek=MIKRORACHUNEK,
        kwota=Decimal("123456.78"),
        nazwa_odbiorcy="ZUS",
        tytul=TYTUL_VAT_MIESIAC,
    )
    assert lancuch.startswith("|PL|79101000712222112200301700|12345678|")


def test_kwota_zero_odmowa_cyfra_000000_znaczy_reczne_wpisanie():
    """Pole 7 o treści `000000` uruchamia RĘCZNE wpisanie kwoty w
    aplikacji banku — kod z zerem byłby zaproszeniem do wpisania dowolnej
    kwoty, więc 0,00 zł odmawia zamiast go wygenerować."""
    with pytest.raises(PodatkiError, match="000000"):
        przelew_qr.lancuch(
            rachunek=MIKRORACHUNEK,
            kwota=Decimal("0.00"),
            nazwa_odbiorcy="ZUS",
            tytul=TYTUL_VAT_MIESIAC,
        )


def test_kwota_ujemna_i_nie_groszowa_odmowa():
    for zla in (Decimal("-1.00"), Decimal("1.234")):
        with pytest.raises(PodatkiError):
            przelew_qr.lancuch(
                rachunek=MIKRORACHUNEK,
                kwota=zla,
                nazwa_odbiorcy="ZUS",
                tytul=TYTUL_VAT_MIESIAC,
            )


def test_pusty_tytul_odmowa_pole_jest_obligatoryjne():
    with pytest.raises(PodatkiError, match="obligatoryjny"):
        przelew_qr.lancuch(
            rachunek=MIKRORACHUNEK,
            kwota=Decimal("1.00"),
            nazwa_odbiorcy="ZUS",
            tytul="  ",
        )


def test_pusta_nazwa_odmowa_pole_jest_obligatoryjne():
    with pytest.raises(PodatkiError, match="obligatoryjne"):
        przelew_qr.lancuch(
            rachunek=MIKRORACHUNEK,
            kwota=Decimal("1.00"),
            nazwa_odbiorcy="   ",
            tytul="Tytuł",
        )


def test_nazwa_do_kodu_ucina_na_granicy_wyrazu_nigdy_w_pol_wyrazu():
    assert przelew_qr.nazwa_do_kodu("URZĄD SKARBOWY W BOLESŁAWCU") == "URZĄD SKARBOWY W"
    assert przelew_qr.nazwa_do_kodu("Zakład Ubezpieczeń Społecznych") == "Zakład Ubezpieczeń"
    # Krótkie nazwy przechodzą bez zmian:
    assert przelew_qr.nazwa_do_kodu("ZUS") == "ZUS"
    # Pierwszy wyraz dłuższy niż 20 znaków: twarde cięcie do limitu,
    # bo pole ma być niepuste.
    dlugi = "PrzedsiębiorstwoWieloosoboweSpółkaZOO"
    assert przelew_qr.nazwa_do_kodu(dlugi) == dlugi[:20]
    assert len(przelew_qr.nazwa_do_kodu(dlugi)) == 20


def test_tytul_przelewu_format_i_limit_32_znaki():
    """Ten sam tytuł co krok 6, w układzie `symbol RRMMM / NIP nip` (okres bez
    znaków rozdzielających, Dz.U. 2026 poz. 537, pole 11). Mieści się w 32 znakach
    pola 11. Symbol jak w formularzu (DRA), nie jak nazwa pozycji."""
    assert TYTUL_ZDROWOTNA_SKROCONY == f"DRA 26M08 / NIP {NIP_TESTOWY}"
    assert len(TYTUL_ZDROWOTNA_SKROCONY) == 26
    assert len(TYTUL_VAT_KWARTAL) == 30
    # Limit pola 11 pilnuje `lancuch`: tytuł o pełnej nazwie pozycji nie wchodzi, a nie jest ucinany.
    dlugi = f"Składka zdrowotna VIII 2026, NIP {NIP_TESTOWY}"
    assert len(dlugi) > 32
    with pytest.raises(PodatkiError, match="32"):
        przelew_qr.lancuch(
            rachunek=RACHUNEK_ZUS,
            kwota=Decimal("432.54"),
            nazwa_odbiorcy="ZUS",
            tytul=dlugi,
        )


def test_rachunek_akceptuje_pl_prefiks_i_odstepy_odmawia_zla_kontrolna():
    assert przelew_qr.normalizuj_rachunek(f"PL {MIKRORACHUNEK}") == MIKRORACHUNEK
    assert przelew_qr.normalizuj_rachunek("74 1010 0071 2222 1111 1111 1100") == RACHUNEK_ZUS
    zly = "11" + MIKRORACHUNEK[2:]  # te same cyfry, zepsuta kontrolna
    with pytest.raises(PodatkiError, match="kontroln"):
        przelew_qr.normalizuj_rachunek(zly)
    with pytest.raises(PodatkiError, match="26 cyfr"):
        przelew_qr.normalizuj_rachunek(MIKRORACHUNEK[:25])


def test_znaki_spoza_zbioru_rekomendacji_odmowa():
    with pytest.raises(PodatkiError, match="spoza zbioru"):
        przelew_qr.lancuch(
            rachunek=MIKRORACHUNEK,
            kwota=Decimal("1.00"),
            nazwa_odbiorcy="Urząd (centralny)",
            tytul="Tytuł",
        )


# --- format: obraz PNG ------------------------------------------------


def test_png_dekoduje_do_tego_samego_ciagu():
    """Dowód od końca: PNG czytany dekoderem QR (jak aplikacja banku)
    daje DOKŁADNIE ciąg, który zbudował `lancuch` — bez zgubionych
    pustych pól na końcu (te trzymają rezerwy rekomendacji)."""
    lancuch = przelew_qr.lancuch(
        rachunek=MIKRORACHUNEK,
        kwota=Decimal("230.00"),
        nazwa_odbiorcy="URZĄD SKARBOWY W BOLESŁAWCU",
        tytul=TYTUL_VAT_MIESIAC,
    )
    bajty = przelew_qr.png(lancuch)
    assert bajty.startswith(b"\x89PNG\r\n\x1a\n")
    obraz = cv2.imdecode(np.frombuffer(bajty, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert obraz is not None
    odczyt, *_ = cv2.QRCodeDetector().detectAndDecode(obraz)
    assert odczyt == lancuch


# --- konfiguracja -----------------------------------------------------


def test_zus_rachunek_skladkowy_odmowa_bez_sekcji_i_przy_pustym(tmp_path):
    """Brak sekcji [zus] i puste pole to ten sam stan „numeru nie wpisano"
    — właściwość odmawia `KonfiguracjaError` z kodem, na wzór
    `kod_urzedu_skarbowego`; czyta ją dziś wyłącznie droga kodu QR
    przelewu składki, więc odmowa dotyka tylko tej pozycji."""
    cfg, conn = _config(tmp_path)
    try:
        with pytest.raises(KonfiguracjaError, match="rachunek_skladkowy"):
            cfg.zus_rachunek_skladkowy
    finally:
        conn.close()
    cfg_pusty, conn_pusty = _config(tmp_path / "pusty", rachunek_zus="")
    try:
        with pytest.raises(KonfiguracjaError, match="PUE/eZUS"):
            cfg_pusty.zus_rachunek_skladkowy
    finally:
        conn_pusty.close()


def test_zus_rachunek_skladkowy_liczbowy_wraca_jako_napis(tmp_path):
    """Wpis bez cudzysłowu (TOML czyta go jako liczbę) wraca jako napis,
    jak `firma_regon` — pełny 26-cyfrowy NRB jako liczbę TOML nie
    pomieści (int64), więc krótszy zapis też musi dojść do walidacji
    formatu, a nie zgubić się po drodze."""
    cfg, conn = _config(tmp_path, rachunek_zus="")
    conn.close()
    (tmp_path / "config.toml").write_text(
        (tmp_path / "config.toml")
        .read_text(encoding="utf-8")
        .replace('rachunek_skladkowy = ""', "rachunek_skladkowy = 74101000712222"),
        encoding="utf-8",
    )
    cfg_liczbowy = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    assert cfg_liczbowy.zus_rachunek_skladkowy == "74101000712222"


# --- usługa: generowanie pliku ---------------------------------------


def test_generuj_vat_zapisuje_png_i_wpis_dziennika(tmp_path):
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_vat(cfg, conn)
        # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy())
        wynik = uslugi_przelew_qr.generuj(
            cfg, conn, OKRES, "vat", kontekst=kontekst_testowy(), dzisiaj=DZISIAJ
        )
        assert wynik.kwota == Decimal("230.00")
        assert wynik.rachunek == MIKRORACHUNEK
        assert wynik.odbiorca == "URZĄD SKARBOWY W"
        assert wynik.tytul == TYTUL_VAT_MIESIAC
        assert wynik.lancuch.startswith("|PL|")
        assert wynik.ostrzezenie == ""  # mikrorachunek wylicza program z NIP-u
        assert wynik.sciezka == (
            tmp_path / "biezace" / "2026" / "przelewy" / "2026-08-qr-przelew-vat.png"
        )
        zawartosc = wynik.sciezka.read_bytes()
        obraz = cv2.imdecode(np.frombuffer(zawartosc, dtype=np.uint8), cv2.IMREAD_COLOR)
        odczyt, *_ = cv2.QRCodeDetector().detectAndDecode(obraz)
        assert odczyt == wynik.lancuch
        wiersz = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'qr_przelew_zapisany'"
        ).fetchone()
        assert wiersz is not None, "plik bez wpisu w dzienniku zdarzeń"
        assert f'"sha256": "{wynik.sha256}"' in wiersz[0]
        assert '"rodzaj": "vat"' in wiersz[0]
        assert '"ostrzezenie": ""' in wiersz[0]
    finally:
        conn.close()


def test_vat_kwartalny_kod_niesie_kwartal_i_jpk_v7k(tmp_path):
    """Kwartalnik płaci VAT jedną wpłatą za kwartał (art. 103 ust. 2 ustawy o VAT).
    Kod za wrzesień (ostatni miesiąc kwartału) niesie kwotę kwartału i tytuł
    `JPK-V7K 26K03` jak krok 6, a nie `VAT-7` za miesiąc. Za sierpień kodu nie ma."""
    from eliczydlo.podatki import profil as podatki_profil

    cfg, conn = _config(tmp_path)
    try:
        _zasiej_vat(cfg, conn, z_profilem=False)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="URZĄD SKARBOWY W BOLESŁAWCU",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )
        with pytest.raises(PodatkiError):
            uslugi_przelew_qr.generuj(
                cfg, conn, OKRES, "vat", kontekst=kontekst_testowy(), dzisiaj=DZISIAJ
            )
        wynik = uslugi_przelew_qr.generuj(
            cfg, conn, "2026-09", "vat", kontekst=kontekst_testowy(), dzisiaj=date(2026, 10, 1)
        )
        assert wynik.tytul == TYTUL_VAT_KWARTAL
        assert wynik.kwota == Decimal("230.00")
    finally:
        conn.close()


def test_generuj_zdrowotna_bierze_rachunek_z_configu(tmp_path):
    cfg, conn = _config(tmp_path, rachunek_zus=RACHUNEK_ZUS)
    _zasiej_profil_miesieczny(conn)
    try:
        wynik = uslugi_przelew_qr.generuj(
            cfg,
            conn,
            OKRES,
            "skladka_zdrowotna",
            kontekst=kontekst_testowy(),
            dzisiaj=DZISIAJ,
        )
        assert wynik.rachunek == RACHUNEK_ZUS
        assert wynik.odbiorca == "Zakład Ubezpieczeń"
        assert wynik.kwota == Decimal("432.54")
        assert wynik.lancuch == (
            "|PL|74101000712222111111111100|043254|Zakład Ubezpieczeń"
            "|DRA 26M08 / NIP 1122003017|||"
        )
        # Fikcyjny rachunek kończy się „1111111111", nie NIP-em płatnika —
        # ostrzeżenie jest, ale kod powstaje (kontrolna poprawna, a ZUS
        # nie publikuje wzoru NRS, więc rozstrzyga właściciel).
        assert "różni się od NIP 1122003017" in wynik.ostrzezenie
        assert "PUE/eZUS" in uslugi_przelew_qr.opis_wyniku(wynik)
    finally:
        conn.close()


def test_generuj_zdrowotna_bez_ostrzezenia_gdy_nip_na_koncu_nrb(tmp_path):
    """NRB o poprawnej kontrolnej, którego ostatnie 10 cyfr to NIP
    płatnika (korpus „10100071 222222" + NIP), przechodzi bez uwag —
    ostrzeżenie dotyka wyłącznie rozbieżności."""
    korpus = "10100071222222" + NIP_TESTOWY
    nrb = mikrorachunek.suma_kontrolna(korpus) + korpus
    assert nrb[-10:] == NIP_TESTOWY
    cfg, conn = _config(tmp_path, rachunek_zus=nrb)
    _zasiej_profil_miesieczny(conn)
    try:
        wynik = uslugi_przelew_qr.generuj(
            cfg,
            conn,
            OKRES,
            "skladka_zdrowotna",
            kontekst=kontekst_testowy(),
            dzisiaj=DZISIAJ,
        )
        assert wynik.rachunek == nrb
        assert wynik.ostrzezenie == ""
    finally:
        conn.close()


def test_generuj_zdrowotna_odmowa_bez_rachunku_w_configu(tmp_path):
    """Rachunku składkowego ZUS nie da się wyliczyć (ZUS nadaje go
    indywidualnie) — puste pole configu to KonfiguracjaError z instrukcją
    („skąd wziąć numer"), nigdy zgadnięty numer."""
    cfg, conn = _config(tmp_path)
    _zasiej_profil_miesieczny(conn)
    try:
        with pytest.raises(KonfiguracjaError, match=r"rachunek_skladkowy"):
            uslugi_przelew_qr.generuj(
                cfg,
                conn,
                OKRES,
                "skladka_zdrowotna",
                kontekst=kontekst_testowy(),
                dzisiaj=DZISIAJ,
            )
    finally:
        conn.close()


def test_generuj_odmowa_gdy_nic_nie_zostalo_do_zaplaty(tmp_path):
    from eliczydlo.uslugi import podatki as uslugi_p

    cfg, conn = _config(tmp_path)
    try:
        _zasiej_vat(cfg, conn)
        # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy())
        uslugi_p.zapisz_wplate(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            rodzaj="vat",
            data_tekst="2026-09-25",
            okres=OKRES,
            kwota_tekst="230",
            uwagi="",
        )
        with pytest.raises(PodatkiError, match="wyrównane"):
            uslugi_przelew_qr.generuj(
                cfg, conn, OKRES, "vat", kontekst=kontekst_testowy(), dzisiaj=DZISIAJ
            )
    finally:
        conn.close()


def test_generuj_odmowa_nieznany_rodzaj_i_pozycja_poza_torem(tmp_path):
    cfg, conn = _config(tmp_path)
    try:
        with pytest.raises(PodatkiError, match="nieznany"):
            uslugi_przelew_qr.generuj(
                cfg, conn, OKRES, "podatek_nieruchomosci", kontekst=kontekst_testowy()
            )
        # JDG nie ma zaliczki CIT (tor spółki):
        with pytest.raises(PodatkiError, match="nie istnieje"):
            uslugi_przelew_qr.generuj(
                cfg, conn, OKRES, "zaliczka_cit", kontekst=kontekst_testowy()
            )
    finally:
        conn.close()


def test_generuj_odmowa_zly_format_okresu(tmp_path):
    cfg, conn = _config(tmp_path)
    try:
        with pytest.raises(PodatkiError, match="RRRR-MM"):
            uslugi_przelew_qr.generuj(
                cfg, conn, "2026-8", "vat", kontekst=kontekst_testowy()
            )
    finally:
        conn.close()


def test_odmowa_nie_zostawia_pliku(tmp_path):
    cfg, conn = _config(tmp_path)
    try:
        with pytest.raises((PodatkiError, KonfiguracjaError)):
            uslugi_przelew_qr.generuj(
                cfg,
                conn,
                OKRES,
                "skladka_zdrowotna",
                kontekst=kontekst_testowy(),
                dzisiaj=DZISIAJ,
            )
        assert not (
            tmp_path / "biezace" / "2026" / "przelewy"
            / f"{OKRES}-qr-przelew-skladka_zdrowotna.png"
        ).exists()
    finally:
        conn.close()


def test_powod_braku_kodu_to_ten_sam_tekst_co_odmowa_zapisu(tmp_path):
    """Okno i strona pokazują powód z `powody_braku_kodu`, a zapis odmawia tym samym tekstem. Składka zdrowotna
    bez rachunku składkowego w configu: powód to treść `KonfiguracjaError` z `generuj`, nie osobne zdanie."""
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_profil_miesieczny(conn)
        platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES, dzisiaj=DZISIAJ)
        powody = uslugi_przelew_qr.powody_braku_kodu(cfg, conn, platnosci, dzisiaj=DZISIAJ)
        assert "rachunek_skladkowy" in powody[wplaty.RODZAJ_SKLADKA_ZDROWOTNA]
        with pytest.raises(KonfiguracjaError) as odmowa:
            uslugi_przelew_qr.generuj(
                cfg,
                conn,
                OKRES,
                wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
                kontekst=kontekst_testowy(),
                dzisiaj=DZISIAJ,
            )
        assert str(odmowa.value) == powody[wplaty.RODZAJ_SKLADKA_ZDROWOTNA]
    finally:
        conn.close()


def test_skladki_spoleczne_wlasciciela_nie_maja_kodu_a_vat_z_kwota_ma(tmp_path):
    """Składki społeczne właściciela nie mają kodu: rodzaj odmawia przed czytaniem kwoty, więc odmowa dotyczy
    także pozycji z kwotą. VAT z kwotą 230,00 zł ma pusty powód, czyli kod powstaje."""
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_vat(cfg, conn)
        # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy())
        platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES, dzisiaj=DZISIAJ)
        vat = next(p for p in platnosci.pozycje if p.rodzaj == wplaty.RODZAJ_VAT)
        skladki = dataclasses.replace(vat, rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA)
        powody = uslugi_przelew_qr.powody_braku_kodu(
            cfg, conn, dataclasses.replace(platnosci, pozycje=(vat, skladki)), dzisiaj=DZISIAJ
        )
        assert powody[wplaty.RODZAJ_VAT] == ""
        assert "nie mają kodu QR" in powody[wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA]

        with pytest.raises(PodatkiError) as odmowa:
            uslugi_przelew_qr.generuj(
                cfg,
                conn,
                OKRES,
                wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
                kontekst=kontekst_testowy(),
                dzisiaj=DZISIAJ,
            )
        assert odmowa.value.kod == "przelew_qr.skladki_spoleczne"
        assert str(odmowa.value) == powody[wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA]
    finally:
        conn.close()


# --- warstwa maszynowa rozstrzygnięcia odbiorcy -----------------------


def test_rozstrzygnij_odbiorce_zwraca_nazwe_lub_komunikat(tmp_path):
    """Trzy stany rozstrzygnięcia w warstwie maszynowej, i pewność, że
    opakowanie `odbiorca_urzedu_skarbowego` zachowuje dawny tekst pozycji
    ekranu (odmowa jako zdanie, nie `None`)."""
    cfg, conn = _config(tmp_path)
    try:
        granice = (date(2026, 8, 1), date(2026, 8, 31))
        nazwa, komunikat = uslugi_podatki.rozstrzygnij_odbiorce_urzedu_skarbowego(
            cfg,
            conn,
            pierwszy_dzien_okresu=granice[0],
            ostatni_dzien_okresu=granice[1],
            data_wytworzenia=DZISIAJ,
        )
        assert nazwa == "URZĄD SKARBOWY W BOLESŁAWCU" and komunikat == ""
        assert uslugi_podatki.odbiorca_urzedu_skarbowego(
            cfg,
            conn,
            pierwszy_dzien_okresu=granice[0],
            ostatni_dzien_okresu=granice[1],
            data_wytworzenia=DZISIAJ,
        ) == "URZĄD SKARBOWY W BOLESŁAWCU"
    finally:
        conn.close()
    cfg, conn = _config(tmp_path / "z", kod_urzedu_skarbowego="9999")
    try:
        nazwa, komunikat = uslugi_podatki.rozstrzygnij_odbiorce_urzedu_skarbowego(
            cfg,
            conn,
            pierwszy_dzien_okresu=date(2026, 8, 1),
            ostatni_dzien_okresu=date(2026, 8, 31),
            data_wytworzenia=DZISIAJ,
        )
        assert nazwa is None and "9999" in komunikat
    finally:
        conn.close()


# --- wiersz poleceń ---------------------------------------------------


def test_reszta_po_wplacie_czesciowej_niesie_kolumne_i_kod_qr(tmp_path):
    """VAT za okres 230,00 zł, wpłacono 80,00 zł: reszta do zapłaty 150,00 zł (liczone ręcznie). Kolumna
    „Kwota do zapłaty” i kod QR niosą tę samą resztę; należność 230,00 zł zostaje w `kwota`."""
    from eliczydlo.uslugi import podatki as uslugi_p
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    cfg, conn = _config(tmp_path)
    try:
        _zasiej_vat(cfg, conn)
        # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy())
        uslugi_p.zapisz_wplate(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            rodzaj="vat",
            data_tekst="2026-09-25",
            okres=OKRES,
            kwota_tekst="80",
            uwagi="",
        )
        pozycje = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES, dzisiaj=DZISIAJ).pozycje
        vat = next(p for p in pozycje if p.rodzaj == "vat")
        assert (vat.kwota, vat.zaplacono, vat.pozostalo) == (
            Decimal("230.00"),
            Decimal("80.00"),
            Decimal("150.00"),
        )
        wynik = uslugi_przelew_qr.generuj(
            cfg, conn, OKRES, "vat", kontekst=kontekst_testowy(), dzisiaj=DZISIAJ
        )
        assert wynik.kwota == Decimal("150.00")
        # Kod niesie resztę, nie należność: pole kwoty w łańcuchu to 15000 groszy (zera wiodące do 6 cyfr).
        assert "|015000|" in wynik.lancuch and "|023000|" not in wynik.lancuch
    finally:
        conn.close()


def test_zaliczka_cit_reszta_nie_odejmuje_wplat_drugi_raz():
    """Zaliczka CIT: należność za miesiąc przed wpłatami tego miesiąca to 1000,00 zł w `kwota`. Wpłacono
    200,00 zł, zostaje 800,00 zł (nie 600,00 zł, jak przy odejmowaniu wpłat drugi raz).

    Pozycję składa `_zobowiazanie_cit`, ta sama funkcja co krok 6, okno i kod QR. Test sprawdza jej wynik,
    a nie dataklasę złożoną ręcznie w teście, która by przeszła przy każdej zmianie usługi."""
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
    from tests.test_uslugi_rozliczenie_spolka import _zaliczka_cit_testowa

    pozycja = uslugi_rozliczenie._zobowiazanie_cit(
        _zaliczka_cit_testowa(podatek_narastajaco="1000", zaplacono="200"),
        tytul="",
        termin="2026-09-20",
        odbiorca="",
        rachunek="",
        wplacono=Decimal("200"),
        powod="",
        kwartalna=False,
        podatek_poprzedni=Decimal("0"),
    )
    assert pozycja.kwota == Decimal("1000")
    assert pozycja.zaplacono == Decimal("200")
    assert pozycja.pozostalo == Decimal("800.00")

def _uruchom(repo: Path, *argv: str) -> int:
    from eliczydlo.__main__ import main

    return main(["--config", str(repo / "config.toml"), *argv])


def test_vat_bez_profilu_odmawia_kodu_i_nazywa_profil(tmp_path):
    """Bez profilu metoda VAT jest nieznana, więc kwoty nie ma i kod QR nie powstaje.
    Odmowa ma nazwać profil podatkowy, a nie stawki (zob. `przelew_qr`)."""
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_vat(cfg, conn, z_profilem=False)
        with pytest.raises(PodatkiError, match="profil") as wyjatek:
            uslugi_przelew_qr.generuj(
                cfg, conn, OKRES, "vat", kontekst=kontekst_testowy(), dzisiaj=DZISIAJ
            )
        assert wyjatek.value.kod == "przelew_qr.kwota_nieznana"
    finally:
        conn.close()


def test_cli_qr_przelew_zapisuje_i_wypisuje_wynik(tmp_path, capsys):
    cfg, conn = _config(tmp_path)
    _zasiej_vat(cfg, conn)
    conn.close()
    # Firma od 14.07.2026 nie ma w programie deklaracji za lipiec, więc P_39 sierpnia wpisuje człowiek (zero).
    assert _uruchom(tmp_path, "jpk", "nadwyzka-otwarcia", "--okres", OKRES, "--kwota", "0") == 0

    kod = _uruchom(
        tmp_path, "podatki", "qr-przelew", "--okres", OKRES, "--rodzaj", "vat"
    )
    wyjscie = capsys.readouterr().out
    assert kod == 0
    sciezka = tmp_path / "biezace" / "2026" / "przelewy" / "2026-08-qr-przelew-vat.png"
    assert f"Zapisano: {sciezka}" in wyjscie
    assert "230,00 zł" in wyjscie
    assert sciezka.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_cli_qr_przelew_odmowa_bez_rachunku_zus(tmp_path, capsys):
    cfg, conn = _config(tmp_path)
    _zasiej_profil_miesieczny(conn)
    conn.close()

    kod = _uruchom(
        tmp_path,
        "podatki",
        "qr-przelew",
        "--okres",
        OKRES,
        "--rodzaj",
        "skladka_zdrowotna",
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD KONFIGURACJI" in wyjscie
    assert "rachunek_skladkowy" in wyjscie
    assert "PUE/eZUS" in wyjscie
    assert "Plik NIE powstał." in wyjscie


def test_ostrzezenie_dra_platnika_o_rachunku_bez_nip_firmy():
    """Rachunek składkowy płatnika (DRA) idzie na ten sam rachunek co składka zdrowotna, więc ostrzeżenie o NIP
    dotyczy także `skladki_zus_platnika`. NRB z poprawną sumą kontrolną kończy się cyframi 9876543210, a NIP firmy to
    1122003017, więc różnica jest. Przed poprawką funkcja zwracała pusty napis dla każdej składki poza zdrowotną.
    Drugi przypadek: NRB kończący się NIP-em firmy nie dostaje uwagi."""
    korpus_obcy = "10100071222222" + "9876543210"
    nrb_obcy = mikrorachunek.suma_kontrolna(korpus_obcy) + korpus_obcy
    korpus_firmy = "10100071222222" + NIP_TESTOWY
    nrb_firmy = mikrorachunek.suma_kontrolna(korpus_firmy) + korpus_firmy

    ostrzezenie = uslugi_przelew_qr._ostrzezenie_rachunku(
        nrb_obcy, NIP_TESTOWY, wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA
    )

    assert "różni się od NIP 1122003017" in ostrzezenie
    assert uslugi_przelew_qr._ostrzezenie_rachunku(nrb_firmy, NIP_TESTOWY, wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA) == ""
