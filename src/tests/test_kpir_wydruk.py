"""`kpir wydruk` — wydruk PDF księgi KPiR.

Kryterium: PDF ma tyle wierszy co `kpir-{rok}.csv` za ten sam rok, a sumy
kolumn są identyczne z sumami z CSV. W venv nie ma biblioteki do czytania
tekstu z PDF (pypdf, pdfplumber), więc test sprawdza warstwę, z której
`zbuduj_pdf` rysuje tabelę: (1) `DaneWydruku` kontra CSV zapisany tym samym
poleceniem CLI, (2) komórki tabeli, którą reportlab dostaje do
narysowania (przechwycony `story`), kontra ten sam CSV. Sam plik: nagłówek
PDF, osadzona czcionka z polskimi literami, liczba stron."""

from __future__ import annotations

import csv
import re
from decimal import Decimal
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas as reportlab_canvas
from reportlab.platypus import Table

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import wydruk
from tests.stare_fikstury import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Zażółć Gęślą Jaźń"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _wstaw(repo: Path, wiersze: list[dict[str, object]]) -> None:
    """Wpisy wprost w `kpir_wpis` — test mierzy odwzorowanie księgi w
    wydruku, nie księgowanie (to ćwiczą testy `kpir.model`)."""
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        db.migruj(conn)
        for lp, w in enumerate(wiersze, start=1):
            pola = {
                "rok": 2026,
                "lp": lp,
                "miesiac": "2026-08",
                "data_zdarzenia": "2026-08-20",
                "kol8_opis": "Usługa",
                "zrodlo_typ": "dowod_wewnetrzny",
                **w,
            }
            conn.execute(
                f"INSERT INTO kpir_wpis ({', '.join(pola)}) "
                f"VALUES ({', '.join('?' for _ in pola)})",
                list(pola.values()),
            )
        conn.commit()
    finally:
        conn.close()


_WIERSZE = [
    {
        "kol3_nr_ksef": "1122003017-20260820-ABCDEF123456-7A",
        "kol5_id_podatkowy_kraj": "PL1111111111",
        "kol8_opis": "Faktura FV/2026/1 — usługa montażu",
        "kol9_wartosc_sprzedanych_towarow": "12345.67",
        "kol11_razem_przychod": "12345.67",
    },
    {
        "kol4_nr_dowodu": "FZ 7/08/2026",
        "kol6_nazwa": 'Żółć & Gęś "Sp.j." <test>',
        "kol7_adres": "ul. Łąkowa 5, 80-001 Gdańsk",
        "kol8_opis": "Zakup materiałów",
        "kol12_zakup_towarow": "1000.10",
        "kol13_koszty_uboczne_zakupu": "20.00",
        "kol16_razem_wydatki": "1020.10",
        "kol19_uwagi": "zażółcona uwaga",
    },
    {
        "kol8_opis": "Odpis amortyzacyjny",
        "zrodlo_typ": "odpis_amortyzacyjny",
        "kol15_pozostale_wydatki": "83.33",
        "kol16_razem_wydatki": "83.33",
        "kol18_koszty_br": "5.00",
    },
    {
        "kol8_opis": "Korekta in minus",
        "kol10_pozostale_przychody": "-100.00",
        "kol11_razem_przychod": "-100.00",
    },
]


def _csv(repo: Path) -> tuple[list[str], list[list[str]]]:
    assert _uruchom(repo, "kpir", "eksportuj", "ksiega", "--rok", "2026") == 0
    with (repo / "dane" / "eksport" / "kpir-2026.csv").open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.reader(f))
    return wiersze[0], wiersze[1:]


def _przygotuj(repo: Path) -> wydruk.DaneWydruku:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return wydruk.przygotuj_dane(conn, 2026, podmiot="Testowy")
    finally:
        conn.close()


def test_dane_wydruku_maja_wiersze_i_sumy_z_csv(repo):
    _wstaw(repo, _WIERSZE)
    naglowek, wiersze_csv = _csv(repo)

    dane = _przygotuj(repo)

    assert len(dane.wiersze) == len(wiersze_csv) == len(_WIERSZE)
    assert [list(w) for w in dane.wiersze] == wiersze_csv
    for nr in wydruk.KOLUMNY_KWOT:
        oczekiwana = sum((Decimal(w[nr - 1]) for w in wiersze_csv), Decimal("0"))
        assert dane.sumy[nr] == oczekiwana, naglowek[nr - 1]
    assert dane.sumy[9] == Decimal("12345.67")
    assert dane.sumy[11] == Decimal("12245.67")
    assert dane.sumy[16] == Decimal("1103.43")


def test_pdf_cli_ma_te_same_wiersze_i_sumy_co_csv(repo, monkeypatch, capsys):
    _wstaw(repo, _WIERSZE)
    _, wiersze_csv = _csv(repo)

    zbudowane: list[list[list[str]]] = []
    oryginal = wydruk.SimpleDocTemplate.build

    def przechwyc(self, story, *args, **kwargs):
        # reportlab opróżnia `story` i przetwarza komórki w trakcie
        # budowania — teksty komórek trzeba odczytać PRZED oryginałem.
        tabela = story[0]
        assert isinstance(tabela, Table)
        zbudowane.append(
            [[p.getPlainText() for p in wiersz] for wiersz in tabela._cellvalues]
        )
        return oryginal(self, story, *args, **kwargs)

    monkeypatch.setattr(wydruk.SimpleDocTemplate, "build", przechwyc)
    plik = repo / "wyjscie" / "ksiega.pdf"

    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026", "--plik", str(plik)) == 0
    assert f"Wydruk KPiR 2026: {plik}" in capsys.readouterr().out

    naglowek, *tresc, razem = zbudowane[0]
    assert len(tresc) == len(wiersze_csv)
    assert len(naglowek) == 19
    assert all(c.startswith(str(n)) for n, c in enumerate(naglowek, start=1))

    def liczba(napis: str) -> Decimal:
        return Decimal(napis.replace(" ", "").replace(",", "."))

    for wiersz_pdf, wiersz_csv in zip(tresc, wiersze_csv, strict=True):
        for nr, (pdf, csv_) in enumerate(zip(wiersz_pdf, wiersz_csv, strict=True), start=1):
            if nr in wydruk.KOLUMNY_KWOT:
                assert liczba(pdf) == Decimal(csv_)
            else:
                assert pdf == csv_
    for nr in wydruk.KOLUMNY_KWOT:
        oczekiwana = sum((Decimal(w[nr - 1]) for w in wiersze_csv), Decimal("0"))
        assert liczba(razem[nr - 1]) == oczekiwana
    assert razem[0] == "Razem — rok 2026"

    tresc_pdf = plik.read_bytes()
    assert tresc_pdf.startswith(b"%PDF-")
    # Czcionka z polskimi literami jest OSADZONA w pliku, nie Helvetica.
    assert b"IBMPlexSans" in tresc_pdf


def test_domyslna_sciezka_to_20_biezace_rok_kpir(repo, capsys):
    _wstaw(repo, _WIERSZE)

    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026") == 0

    plik = repo / "biezace" / "2026" / "kpir" / "kpir-2026.pdf"
    assert plik.is_file()
    assert str(plik) in capsys.readouterr().out


def test_wiele_stron_zachowuje_komplet_wierszy(repo, tmp_path):
    _wstaw(
        repo,
        [
            {"kol8_opis": f"Zdarzenie {i}", "kol11_razem_przychod": "1.00",
             "kol10_pozostale_przychody": "1.00"}
            for i in range(300)
        ],
    )
    plik = tmp_path / "duza.pdf"

    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026", "--plik", str(plik)) == 0

    strony = re.findall(rb"/Type /Page\b(?!s)", plik.read_bytes())
    assert len(strony) > 1
    dane = _przygotuj(repo)
    assert len(dane.wiersze) == 300
    assert dane.sumy[11] == Decimal("300.00")


def test_pdf_jest_deterministyczny(repo, tmp_path):
    _wstaw(repo, _WIERSZE)
    a, b = tmp_path / "a.pdf", tmp_path / "b.pdf"

    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026", "--plik", str(a)) == 0
    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026", "--plik", str(b)) == 0

    assert a.read_bytes() == b.read_bytes()


def test_rok_bez_wpisow_odmawia_i_nie_pisze_pliku(repo, tmp_path, capsys):
    plik = tmp_path / "pusta.pdf"

    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026", "--plik", str(plik)) == 1

    assert "nie ma wpisów" in capsys.readouterr().out
    assert not plik.exists()


# --- podsumowania miesięczne i stan zamknięcia (objaśnienia do wzoru KPiR, pkt 19) ---

_KOL_SUM = (9, 10, 11, 12, 13, 14, 15, 16, 18)


def _wpis_w_miesiacu(miesiac: str, **kolumny: object) -> dict[str, object]:
    return {"miesiac": miesiac, "data_zdarzenia": f"{miesiac}-15", **kolumny}


def _zamknij(repo: Path, *okresy: str) -> None:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        db.migruj(conn)
        for okres in okresy:
            conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES (?)", (okres,))
        conn.commit()
    finally:
        conn.close()


# Lp. NIE rośnie razem z miesiącem (wpis wstecz do otwartego sierpnia po
# wpisie z września) — wiersze księgi zostają w kolejności Lp. jak w CSV.
_WIERSZE_MIESIECY = [
    _wpis_w_miesiacu("2026-08", kol9_wartosc_sprzedanych_towarow="1000.00", kol11_razem_przychod="1000.00"),
    _wpis_w_miesiacu(
        "2026-09",
        kol15_pozostale_wydatki="250.25",
        kol16_razem_wydatki="250.25",
        kol18_koszty_br="7.00",
    ),
    _wpis_w_miesiacu("2026-08", kol10_pozostale_przychody="30.50", kol11_razem_przychod="30.50"),
    _wpis_w_miesiacu("2026-09", kol9_wartosc_sprzedanych_towarow="400.00", kol11_razem_przychod="400.00"),
]


def test_sumy_miesieczne_z_tych_samych_komorek_co_csv(repo):
    _wstaw(repo, _WIERSZE_MIESIECY)
    _zamknij(repo, "2026-08")
    _, wiersze_csv = _csv(repo)

    dane = _przygotuj(repo)

    assert [list(w) for w in dane.wiersze] == wiersze_csv
    assert [m.miesiac for m in dane.miesiace] == [f"2026-{n:02d}" for n in range(8, 13)]
    rosnaco = {nr: Decimal("0") for nr in _KOL_SUM}
    for m in dane.miesiace:
        z_csv = [w for w in wiersze_csv if w[1][:7] == m.miesiac]
        assert m.wpisy == len(z_csv)
        for nr in _KOL_SUM:
            oczekiwana = sum((Decimal(w[nr - 1]) for w in z_csv), Decimal("0"))
            assert m.sumy[nr] == oczekiwana
            rosnaco[nr] += oczekiwana
            assert m.narastajaco[nr] == rosnaco[nr]
    sierpien, wrzesien, *reszta = dane.miesiace
    assert sierpien.sumy[11] == Decimal("1030.50")
    assert wrzesien.sumy[16] == Decimal("250.25")
    assert wrzesien.narastajaco[11] == Decimal("1430.50")
    assert all(m.wpisy == 0 and m.sumy[11] == 0 for m in reszta)
    # Ostatni wiersz narastająco = suma roczna księgi.
    assert dane.miesiace[-1].narastajaco == dane.sumy


def test_sumy_miesieczne_ida_po_okresie_ksiegowym_a_nie_po_dacie_zdarzenia(repo):
    # Wpis z datą zdarzenia w sierpniu, zaksięgowany do października (program na to pozwala). Suma idzie do miesiąca
    # księgowania (`kpir_wpis.miesiac`). Ręcznie: sierpień 1 000,00 + 30,50 = 1 030,50 zł (bez wpisu październikowego),
    # wrzesień 400,00 zł, październik 77,00 zł.
    _wstaw(repo, _WIERSZE_MIESIECY + [_wpis_w_miesiacu("2026-10", data_zdarzenia="2026-08-20", kol11_razem_przychod="77.00")])
    _zamknij(repo, "2026-08")

    po_miesiacu = {m.miesiac: m for m in _przygotuj(repo).miesiace}

    assert po_miesiacu["2026-08"].wpisy == 2
    assert po_miesiacu["2026-08"].sumy[11] == Decimal("1030.50")
    assert po_miesiacu["2026-09"].sumy[11] == Decimal("400.00")
    assert po_miesiacu["2026-10"].wpisy == 1
    assert po_miesiacu["2026-10"].sumy[11] == Decimal("77.00")


def test_stan_zamkniecia_w_naglowku(repo):
    _wstaw(repo, _WIERSZE_MIESIECY)
    _zamknij(repo, "2026-08")

    dane = _przygotuj(repo)

    assert [(m.miesiac, m.zamkniety) for m in dane.miesiace][:3] == [
        ("2026-08", True),
        ("2026-09", False),
        ("2026-10", False),
    ]
    opis = wydruk.opis_stanu(dane)
    assert "WYDRUK ROBOCZY" in opis
    assert "otwarte: 2026-09, 2026-10, 2026-11, 2026-12" in opis
    assert "zamknięte: 2026-08" in opis
    assert "rok niezamknięty" in opis


def test_komplet_zamknietych_miesiecy_nie_jest_wydrukiem_roboczym(repo):
    _wstaw(repo, _WIERSZE_MIESIECY)
    _zamknij(repo, *(f"2026-{n:02d}" for n in range(8, 13)))

    opis = wydruk.opis_stanu(_przygotuj(repo))

    assert "ROBOCZY" not in opis
    assert opis.startswith("Wszystkie miesiące zamknięte")


def _przechwyc_teksty_canvasu(monkeypatch) -> list[str]:
    """Teksty z `drawString` i `drawRightString` w kolejności rysowania, jak w `test_faktury_wizualizacja`."""
    teksty: list[str] = []
    for nazwa in ("drawString", "drawRightString"):
        oryginal = getattr(reportlab_canvas.Canvas, nazwa)

        def przechwyc(self, x, y, tekst, *a, _oryginal=oryginal, **kw):
            teksty.append(tekst)
            return _oryginal(self, x, y, tekst, *a, **kw)

        monkeypatch.setattr(reportlab_canvas.Canvas, nazwa, przechwyc)
    return teksty


def test_naglowek_kazdej_strony_niesie_tytul_i_stan_zamkniecia(repo, tmp_path, monkeypatch):
    # Napis stanu (WYDRUK ROBOCZY przy otwartym miesiącu) ma trafić na każdą stronę PDF, nie tylko do `opis_stanu`.
    # Ręcznie: każda strona rysuje tytuł, napis stanu i numer strony, więc tytuł i stan są tyle razy, ile stron.
    _wstaw(repo, _WIERSZE_MIESIECY)
    _zamknij(repo, "2026-08")
    teksty = _przechwyc_teksty_canvasu(monkeypatch)

    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026", "--plik", str(tmp_path / "naglowek.pdf")) == 0

    dane = _przygotuj(repo)
    stan = wydruk.opis_stanu(dane)
    # Tytuł z CLI składa `uslugi.kpir.drukuj_ksiege` z nazwy i NIP z configu, nie z podmiotu z `_przygotuj`.
    tytul = f"Zażółć Gęślą Jaźń, NIP {NIP_TESTOWY} — Podatkowa księga przychodów i rozchodów, rok 2026"
    strony = [t for t in teksty if t.startswith("Strona ")]
    assert len(strony) >= 1
    assert "WYDRUK ROBOCZY" in stan
    assert teksty.count(stan) == len(strony)
    assert teksty.count(tytul) == len(strony)


def test_pdf_ma_tabele_podsumowania_miesiecznego(repo, monkeypatch):
    _wstaw(repo, _WIERSZE_MIESIECY)
    _zamknij(repo, "2026-08")
    _, wiersze_csv = _csv(repo)
    zbudowane: list[list[list[str]]] = []
    oryginal = wydruk.SimpleDocTemplate.build

    def przechwyc(self, story, *args, **kwargs):
        zbudowane.extend(
            [[p.getPlainText() for p in w] for w in t._cellvalues]
            for t in story
            if isinstance(t, Table)
        )
        return oryginal(self, story, *args, **kwargs)

    monkeypatch.setattr(wydruk.SimpleDocTemplate, "build", przechwyc)
    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026") == 0

    ksiega, miesieczna = zbudowane
    assert len(ksiega) == len(wiersze_csv) + 2  # nagłówek + wiersze + Razem
    naglowek, sierpien, sierpien_nar, wrzesien, *_, razem = miesieczna

    def liczba(napis: str) -> Decimal:
        return Decimal(napis.replace(" ", "").replace(",", "."))

    assert sierpien[:2] == ["2026-08", "zamknięty"]
    assert wrzesien[:2] == ["2026-09", "OTWARTY"]
    assert sierpien_nar[1] == "narastająco od początku roku"
    # Kolejność kolumn kwot: 9-16, 18 (po trzech kolumnach opisowych).
    assert liczba(sierpien[3 + _KOL_SUM.index(11)]) == Decimal("1030.50")
    assert liczba(wrzesien[3 + _KOL_SUM.index(16)]) == Decimal("250.25")
    assert razem[0] == "Razem — rok 2026"
    for i, nr in enumerate(_KOL_SUM):
        oczekiwana = sum((Decimal(w[nr - 1]) for w in wiersze_csv), Decimal("0"))
        assert liczba(razem[3 + i]) == oczekiwana
    assert len(naglowek) == 3 + len(_KOL_SUM)


# --- zapis atomowy (pkt 8) ---


def test_udany_wydruk_nie_zostawia_pliku_tymczasowego(repo, tmp_path):
    _wstaw(repo, _WIERSZE)
    plik = tmp_path / "ok.pdf"

    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026", "--plik", str(plik)) == 0

    assert plik.is_file()
    assert not (tmp_path / "ok.pdf.tmp").exists()


def test_zajety_plik_docelowy_daje_blad_i_zachowuje_poprzedni(repo, tmp_path, monkeypatch, capsys):
    _wstaw(repo, _WIERSZE)
    plik = tmp_path / "otwarty.pdf"
    plik.write_bytes(b"POPRZEDNI DOBRY PLIK")

    def odmow(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied", str(plik))

    monkeypatch.setattr(wydruk.os, "replace", odmow)

    assert _uruchom(repo, "kpir", "wydruk", "--rok", "2026", "--plik", str(plik)) == 1

    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: nie udało się zapisać wydruku KPiR 2026")
    assert "Poprzedni plik" in wyjscie
    assert plik.read_bytes() == b"POPRZEDNI DOBRY PLIK"
    assert not (tmp_path / "otwarty.pdf.tmp").exists()
