"""Testy `faktury.wizualizacja` — dowód generacji PDF i poprawności URL
KOD I wprost wobec formatu z `ksef/README.md` (host testowy `-test`,
NIP sprzedawcy, data DD-MM-YYYY, SHA-256 treści faktury w Base64URL)."""

from __future__ import annotations

import base64
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from hashlib import sha256

import pytest
from PIL import Image
from reportlab.pdfgen import canvas as reportlab_canvas

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury, ZaliczkaRozliczana
from eliczydlo.faktury.wizualizacja import Marka, generuj_pdf, kod_i_url, marka_z_konfiguracji

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"
)


def _dane() -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/1",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1500.00"),
                stawka_vat="zw",
            ),
        ),
    )


def test_kod_i_url_format_srodowisko_test():
    xml_bytes = b"<Faktura>tresc</Faktura>"
    url = kod_i_url("test", "1122003017", date(2026, 8, 25), xml_bytes)

    hash_reczny = base64.urlsafe_b64encode(sha256(xml_bytes).digest()).decode().rstrip("=")
    assert url == f"https://qr-test.ksef.mf.gov.pl/invoice/1122003017/25-08-2026/{hash_reczny}"


def test_kod_i_url_format_srodowisko_prod():
    xml_bytes = b"<Faktura>inna</Faktura>"
    url = kod_i_url("prod", "1122003017", date(2026, 1, 5), xml_bytes)
    assert url.startswith("https://qr.ksef.mf.gov.pl/invoice/1122003017/05-01-2026/")
    assert "-test" not in url


def test_generuj_pdf_zapisuje_plik_z_naglowkiem_pdf_i_etykieta_offline(tmp_path):
    dane = _dane()
    xml_bytes = b"<Faktura>tresc-do-hashowania</Faktura>"
    sciezka = tmp_path / "FV_2026_1.pdf"

    wynik = generuj_pdf(dane, xml_bytes, srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=sciezka)

    assert wynik == sciezka
    assert sciezka.is_file()
    tresc = sciezka.read_bytes()
    assert tresc[:5] == b"%PDF-"
    assert tresc.rstrip().endswith(b"%%EOF")
    assert sciezka.stat().st_size > 1000  # dowód, że QR faktycznie się wyrenderował, nie pusta strona


def test_generuj_pdf_osadza_czcionke_z_polskimi_literami_nie_helvetice(tmp_path):
    """FV/2026/1 wyszła z pustymi kwadratami zamiast ą, ę, ł, ż: wbudowana
    Helvetica ma kodowanie WinAnsi. Polskie litery muszą iść osadzonym
    IBM Plex Sans z pakietu, a on sam musi mieć dla nich glify."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    sciezka = tmp_path / "pl.pdf"
    generuj_pdf(_dane(), b"<Faktura/>", srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=sciezka)

    surowe = sciezka.read_bytes()
    assert b"IBMPlexSans" in surowe
    assert b"Helvetica" not in surowe
    for nazwa in ("IBMPlexSans-Regular", "IBMPlexSans-SemiBold", "IBMPlexSans-Italic", "IBMPlexSans-Light"):
        czcionka = pdfmetrics.getFont(nazwa)
        assert isinstance(czcionka, TTFont), nazwa
        mapa = czcionka.face.charToGlyph
        assert all(ord(litera) in mapa for litera in "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ„”"), nazwa


def test_generuj_pdf_z_numerem_ksef(tmp_path):
    dane = _dane()
    xml_bytes = b"<Faktura>inna-tresc</Faktura>"
    sciezka = tmp_path / "FV_2026_2.pdf"

    generuj_pdf(dane, xml_bytes, srodowisko="test", nr_ksef="1234567890-20260825-ABCDEF123456-A1", sciezka_wyjsciowa=sciezka)

    assert sciezka.is_file()
    assert sciezka.stat().st_size > 1000


def _przechwyc_teksty(monkeypatch) -> list[str]:
    """Teksty z `drawString`/`drawRightString` w kolejności rysowania —
    to, co faktycznie trafia na stronę, bez parsowania PDF-a."""
    teksty: list[str] = []
    for nazwa in ("drawString", "drawRightString"):
        oryginal = getattr(reportlab_canvas.Canvas, nazwa)

        def przechwyc(self, x, y, tekst, *a, _oryginal=oryginal, **kw):
            teksty.append(tekst)
            return _oryginal(self, x, y, tekst, *a, **kw)

        monkeypatch.setattr(reportlab_canvas.Canvas, nazwa, przechwyc)
    return teksty


def _obrazy_marki(katalog):
    logo = katalog / "logo.png"
    Image.new("RGBA", (90, 48), (236, 0, 140, 255)).save(logo)
    znak = katalog / "znak.png"
    Image.new("RGBA", (40, 37), (39, 59, 118, 13)).save(znak)
    return logo, znak


def test_pdf_z_marka_ma_logo_znak_wodny_kontakt_i_regon(tmp_path, monkeypatch):
    teksty = _przechwyc_teksty(monkeypatch)
    logo, znak = _obrazy_marki(tmp_path)
    marka = Marka(logo=logo, znak_wodny=znak, kolory=("#1F4E79", "#2E86C1"),
                  kontakt=("tel. 500 100 200", "www.kowalski.example"), regon="112200301")
    sciezka = tmp_path / "m.pdf"

    generuj_pdf(_dane(), b"<Faktura/>", srodowisko="test", nr_ksef=None,
                sciezka_wyjsciowa=sciezka, marka=marka)

    surowe = sciezka.read_bytes()
    assert surowe.count(b"/Subtype /Image") >= 3  # logo, znak wodny, QR
    assert b"Helvetica" not in surowe
    assert "tel. 500 100 200" in teksty
    assert any("REGON 112200301" in t for t in teksty)


def test_dluga_nazwa_nie_jest_obcinana_a_faktura_lamie_strony_z_numeracja(tmp_path, monkeypatch):
    """Stara wizualizacja obcinała nazwę do 38 znaków i rysowała pozycje
    za dolną krawędzią kartki. Nazwa ma się złamać w wiersze, tabela —
    przejść na kolejną stronę, a stopka powiedzieć, która to strona."""
    teksty = _przechwyc_teksty(monkeypatch)
    nazwa = ("Wdrożenie systemu ewidencji przesyłek — moduł magazynowy z integracją "
             "czytników kodów i migracją danych z arkuszy")
    pozycje = tuple(
        PozycjaFaktury(nazwa=nazwa, ilosc=Decimal("1"), jm="kpl", cena_netto=Decimal("100"), stawka_vat="zw")
        for _ in range(40)
    )
    sciezka = tmp_path / "dlugi.pdf"

    generuj_pdf(replace(_dane(), pozycje=pozycje), b"<Faktura/>", srodowisko="test",
                nr_ksef=None, sciezka_wyjsciowa=sciezka)

    stron = len(re.findall(rb"/Type /Page\b(?!s)", sciezka.read_bytes()))
    assert stron > 1
    assert f"strona 1 z {stron}" in teksty and f"strona {stron} z {stron}" in teksty
    assert "40" in teksty
    narysowane = " ".join(teksty)
    assert all(slowo in narysowane for slowo in nazwa.split())


def test_slownie_termin_w_dniach_i_stawki_w_kolejnosci_ustawowej(tmp_path, monkeypatch):
    teksty = _przechwyc_teksty(monkeypatch)
    pozycje = tuple(
        PozycjaFaktury(nazwa=f"Usługa {s}", ilosc=Decimal("1"), jm="usł.",
                       cena_netto=Decimal("100.00"), stawka_vat=s)
        for s in ("0", "23", "8")
    )
    dane = replace(_dane(), tryb_vat="vat", pozycje=pozycje, termin_platnosci=date(2026, 9, 1),
                   rachunek_iban="PL27114020040000300201355387")

    generuj_pdf(dane, b"<Faktura/>", srodowisko="test", nr_ksef=None,
                sciezka_wyjsciowa=tmp_path / "s.pdf")

    assert "słownie: trzysta trzydzieści jeden złotych 00/100" in teksty
    assert "01.09.2026 (7 dni)" in teksty
    # Podsumowanie rysuje się kilka razy (pomiar, dwa przebiegi) — wystarczy pierwszy.
    blok = teksty[teksty.index("STAWKA"):teksty.index("DO ZAPŁATY")]
    assert [t for t in blok if t in {"23%", "8%", "0%"}] == ["23%", "8%", "0%"]


def _cfg(katalog, faktura: dict | None) -> Konfiguracja:
    dane: dict = {"firma": {"nip": "1122003017", "regon": "112200301"}}
    if faktura is not None:
        dane["faktura"] = faktura
    return Konfiguracja(katalog_glowny=katalog, dane_surowe=dane)


def test_marka_z_konfiguracji_bez_sekcji_to_faktura_bez_logo_w_czerni(tmp_path):
    assert marka_z_konfiguracji(_cfg(tmp_path, None)) == Marka(regon="112200301")


def test_marka_z_konfiguracji_sciezki_wzgledem_katalogu_configu(tmp_path):
    (tmp_path / "marka").mkdir()
    _obrazy_marki(tmp_path / "marka")

    marka = marka_z_konfiguracji(_cfg(tmp_path, {
        "logo": "marka/logo.png", "znak_wodny": "marka/znak.png",
        "kolory": ["#1F4E79", "#2E86C1"], "kontakt": ["tel. 500 100 200"],
    }))

    assert marka.logo == tmp_path / "marka" / "logo.png"
    assert marka.znak_wodny == tmp_path / "marka" / "znak.png"
    assert marka.kolory == ("#1F4E79", "#2E86C1")
    assert marka.kontakt == ("tel. 500 100 200",)


def test_pusty_wpis_logo_i_znaku_to_faktura_bez_obrazow(tmp_path):
    # Wzór serwera zostawia logo i znak wodny puste do uzupełnienia: to brak obrazu, a nie odmowa wystawienia.
    marka = marka_z_konfiguracji(_cfg(tmp_path, {"logo": "", "znak_wodny": ""}))
    assert marka == Marka(regon="112200301")


@pytest.mark.parametrize("faktura", [
    {"logo": "marka/nie-ma.png"},
    {"logo": 5},
    {"kolory": ["magenta"]},
    {"kolory": ["#1F4E79", "#2E86C1", "#000000"]},
    {"kolory": 5},
    {"kontakt": "tel. 500 100 200"},
])
def test_marka_z_konfiguracji_odmawia_zlego_wpisu(tmp_path, faktura):
    with pytest.raises(KonfiguracjaError, match=r"\[faktura\]"):
        marka_z_konfiguracji(_cfg(tmp_path, faktura))


def test_faktura_zwolniona_ma_podstawe_zwolnienia(tmp_path, monkeypatch):
    """Art. 106e ust. 1 pkt 19 ustawy o VAT: faktura zwolniona wskazuje
    przepis zwolnienia. Napis może się złamać, więc sprawdzamy całość."""
    teksty = _przechwyc_teksty(monkeypatch)

    generuj_pdf(_dane(), b"<Faktura/>", srodowisko="test", nr_ksef=None,
                sciezka_wyjsciowa=tmp_path / "zw.pdf")

    assert "art. 113 ust. 1 ustawy o VAT" in " ".join(teksty)
    assert "FAKTURA" in teksty and "FAKTURA VAT" not in teksty


def test_faktura_sme_ma_podstawe_numer_ex_i_panstwo_jak_w_p_19c(tmp_path, monkeypatch):
    """Wydruk ma tę samą podstawę co P_19C w XML wysłanym do KSeF (art. 113b ust. 1), bez
    podstawy krajowej z art. 113 ust. 1, której faktura SME nie ma."""
    teksty = _przechwyc_teksty(monkeypatch)
    dane = replace(_dane(), zwolnienie_sme_kraj="DE", zwolnienie_sme_ex="PL123456EX")

    generuj_pdf(dane, b"<Faktura/>", srodowisko="test", nr_ksef=None,
                sciezka_wyjsciowa=tmp_path / "sme.pdf")

    # Zdanie może się złamać na kilka napisów, więc sprawdzam krótkie fragmenty po złączeniu.
    laczny = " ".join(teksty)
    assert "art. 113b ust. 1" in laczny
    assert "numer EX PL123456EX" in laczny
    assert "państwo DE" in laczny
    assert "art. 113 ust. 1" not in laczny


def test_zaliczka_potwierdza_zaplate_i_nie_wzywa_do_przelewu(tmp_path, monkeypatch):
    """Zamówienie 3000,00 netto, podatek 690,00, brutto 3690,00. Wpłynęło 1230,00 zł, więc PDF nie ma
    wezwania do zapłaty ani rachunku, a kwoty zamówienia ma (art. 106f ust. 1 pkt 4 ustawy o VAT)."""
    teksty = _przechwyc_teksty(monkeypatch)
    dane = replace(
        _dane(),
        numer="ZAL/2026/1",
        data_wystawienia=date(2026, 3, 12),
        data_sprzedazy=date(2026, 3, 10),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Projekt instalacji",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("3000.00"),
                stawka_vat="23",
            ),
        ),
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 3, 10)),
    )

    generuj_pdf(dane, b"<Faktura/>", srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=tmp_path / "zal.pdf")

    laczny = " ".join(teksty).replace("\u00a0", " ").replace("\u202f", " ")
    assert "OTRZYMANA ZAPŁATA" in teksty and "Data otrzymania zapłaty" in teksty
    assert "DO ZAPŁATY" not in teksty
    assert "Numer rachunku" not in teksty and "przelew" not in teksty
    assert "kwota podatku 690,00 PLN" in laczny
    assert re.search(r"netto 3 ?000,00, podatek 690,00, brutto 3 ?690,00 PLN", laczny), laczny


def test_faktura_do_paragonu_nie_wzywa_do_zaplaty_bo_zaplacono_przy_kasie(tmp_path, monkeypatch):
    """Sprzedaż 100,00 zł netto, VAT 23 %, brutto 123,00 zł, zapłacona przy kasie (paragon). Kafel mówi
    ZAPŁACONO, a PDF nie ma terminu, formy płatności ani rachunku do przelewu."""
    teksty = _przechwyc_teksty(monkeypatch)
    dane = replace(
        _dane(),
        faktura_do_paragonu=True,
        rachunek_iban="PL61109010140000071219812874",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat="23",
            ),
        ),
        tryb_vat="vat",
    )

    generuj_pdf(dane, b"<Faktura/>", srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=tmp_path / "fp.pdf")

    laczny = " ".join(teksty).replace("\u00a0", " ").replace("\u202f", " ")
    assert "ZAPŁACONO" in teksty and "123,00" in laczny
    assert "DO ZAPŁATY" not in teksty
    assert "Numer rachunku" not in teksty and "przelew" not in teksty
    assert "Termin płatności" not in teksty


def test_rozliczenie_ma_tytul_i_liste_odliczonych_zaliczek(tmp_path, monkeypatch):
    """ROZ (art. 106f ust. 3): tytuł i wykaz zaliczek, z których wynikają sumy pozostałe.
    Zaliczka 1230,00 brutto przy 23%: netto 1000,00, VAT 230,00."""
    teksty = _przechwyc_teksty(monkeypatch)
    zaliczka = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 3, 10))
    dane = replace(
        _dane(),
        numer="ROZ/2026/1",
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Projekt instalacji",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("3000.00"),
                stawka_vat="23",
            ),
        ),
        rozliczone_zaliczki=(ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=None, zaliczka=zaliczka),),
    )

    sciezka = generuj_pdf(dane, b"<Faktura/>", srodowisko="test", nr_ksef=None,
                          sciezka_wyjsciowa=tmp_path / "roz.pdf")

    assert sciezka.read_bytes()[:5] == b"%PDF-"
    assert "FAKTURA ROZLICZENIOWA" in teksty
    assert "ODLICZONE ZALICZKI" in teksty
    assert any(t.startswith("ZAL/2026/1 z dnia") for t in teksty)


def test_rozliczenie_podaje_numer_ksef_zaliczki_pod_jej_wierszem(tmp_path, monkeypatch):
    """Art. 106f ust. 3: faktura ROZ wymienia numer KSeF zaliczki, gdy jest nadany. Numer stoi pod wierszem
    tej zaliczki (ZAL/2026/1), a nie gdziekolwiek na stronie. Numer fikcyjny."""
    teksty = _przechwyc_teksty(monkeypatch)
    nr_ksef = "0000000000-20260310-0A1B2C3D4E5F-6A7B8C9D0E1F-AA"
    zaliczka = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 3, 10))
    dane = replace(
        _dane(),
        numer="ROZ/2026/1",
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Projekt instalacji",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("3000.00"),
                stawka_vat="23",
            ),
        ),
        rozliczone_zaliczki=(ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=nr_ksef, zaliczka=zaliczka),),
    )

    generuj_pdf(dane, b"<Faktura/>", srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=tmp_path / "roz.pdf")

    wiersz_zaliczki = next(i for i, t in enumerate(teksty) if t.startswith("ZAL/2026/1 z dnia"))
    assert teksty.index(f"Nr KSeF: {nr_ksef}") == wiersz_zaliczki + 2
