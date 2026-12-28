"""Dekretacja dokumentów: schemat jako dane, most dokument → dekret,
storno przy korekcie.

Cztery rzeczy, których pilnują testy tego pliku, i po
jednym zdaniu, dlaczego każda jest osobna:

* **Schemat jest DANYMI.** Odpowiedź na pytanie „na jakie konta idzie
  faktura sprzedaży" ma dać się przeczytać z jednej struktury, bez
  czytania funkcji — i test czyta ją tak samo, jak przeczytałby ją
  człowiek.
* **Kwoty dekretu są kwotami dokumentu.** Nie „mniej więcej" i nie po
  zaokrągleniu: grosz zgubiony przy dekretacji wywraca zestawienie
  obrotów i sald, czyli jedyną kontrolę całego toru.
* **Most dokument → dekret jest JEDNOZNACZNY.** Jeden dokument, jeden
  czynny dekret. Storno dziedziczy `dokument_id` po dekrecie pierwotnym,
  więc bez wykluczenia storn pytanie „czy ta faktura jest zaksięgowana"
  miałoby po korekcie dwie odpowiedzi.
* **Storno domyka rozrachunek.** Saldo konta po stornie wraca do zera —
  rozrachunek, który zostałby otwarty, byłby długiem bez pokrycia w
  księdze i rozbiłby `rozrachunki.zgodnosc_z_ksiega`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.ksiegi import dekretacja, model, plan_kont, rozrachunki, osoba
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi.dekretacja import KwotyDokumentu
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_SPRZEDAZ = date(2027, 3, 10)
_TERMIN = date(2027, 3, 24)
_NIP_KONTRAHENTA = "1111111111"
_KONTO_ODBIORCY = f"200.{_NIP_KONTRAHENTA}"
_KONTO_DOSTAWCY = f"210.{_NIP_KONTRAHENTA}"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_TESTOWY)
    model.otworz_okres(polaczenie, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(polaczenie, nazwa="Anna Testowa", od=_START)
    plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=_START)
    yield polaczenie
    polaczenie.close()


def _dowod(conn: sqlite3.Connection, *, numer: str = "FV/2027/1") -> int:
    """Wiersz `dokument` wstawiony wprost.

    Produkcyjnie robi to `faktury.wystaw` (własna faktura) albo
    `ksef.pull` (faktura zakupu); tutaj dekretacja jest przedmiotem
    pomiaru, a nie droga, którą dowód powstał."""
    cur = conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, sciezka, zrodlo)
        VALUES ('faktura_sprzedazy', ?, ?, ?, 'wystawienie')
        """,
        (numer, _NIP_KONTRAHENTA, f"20_BIEZACE/{numer.replace('/', '_')}.xml"),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def _kwoty(netto: str = "1000.00", vat: str = "230.00", brutto: str = "1230.00"):
    return KwotyDokumentu(
        netto=Decimal(netto), vat=Decimal(vat), brutto=Decimal(brutto)
    )


def _zadekretuj_sprzedaz(conn: sqlite3.Connection, **nadpisania: object):
    parametry: dict[str, object] = {
        "wzor": dekretacja.schemat("sprzedaz_krajowa"),
        "kwoty": _kwoty(),
        "data_operacji": _SPRZEDAZ,
        "data_zaksiegowania": _SPRZEDAZ,
        "opis": "Faktura FV/2027/1",
        "nip": _NIP_KONTRAHENTA,
        "nazwa_kontrahenta": "Odbiorca sp. z o.o.",
        "termin": _TERMIN,
    }
    parametry.update(nadpisania)
    return dekretacja.zadekretuj(conn, **parametry)  # type: ignore[arg-type]


# --- schemat jako dane ---


def test_schemat_sprzedazy_czyta_sie_jak_polecenie_ksiegowania():
    """Trzy wiersze i czwarty dla podatku państwa konsumenta (OSS), każdy z rolą, kontem, stroną i kwotą źródłową — i
    ani jednego `if` po drodze. To jest cały zakres:
    „reguły dekretacji jako dane, nie jako `if`-y"."""
    wzor = dekretacja.schemat("sprzedaz_krajowa")
    assert [(w.rola, w.konto, w.strona, w.zrodlo) for w in wzor.wiersze] == [
        ("naleznosc", "200", "Wn", "brutto"),
        ("przychod", "700", "Ma", "netto"),
        ("vat_nalezny", "221", "Ma", "vat"),
        ("vat_panstwa_konsumenta", "220", "Ma", "vat_panstwa"),
    ]


def test_schemat_zakupu_zostawia_konto_kosztowe_do_wskazania():
    """Faktura zakupu nie niesie informacji, czy kupiono usługę obcą,
    materiał czy paliwo. `konto = None` jest ODMOWĄ, nie luką."""
    wzor = dekretacja.schemat("zakup_krajowy")
    assert wzor.role_do_wskazania == ("koszt",)
    assert [w.konto for w in wzor.wiersze if w.rola != "koszt"] == ["222", "210"]


def test_nieznany_schemat_wymienia_znane():
    with pytest.raises(KsiegiError) as blad:
        dekretacja.schemat("sprzedaz_wewnatrzwspolnotowa")
    assert blad.value.kod == "ksiegi.schemat_nieznany"
    assert "sprzedaz_krajowa" in str(blad.value)


def test_dopisanie_schematu_nie_wymaga_zmiany_kodu_wykonywalnego():
    """Nowy rodzaj dokumentu to nowy WIERSZ w `SCHEMATY`, a `zbuduj_
    pozycje` ma go obsłużyć bez zmiany. Mierzone schematem zbudowanym w
    teście, którego moduł nie zna."""
    wlasny = dekretacja.SchematDekretu(
        nazwa="darowizna",
        opis="Darowizna pieniężna",
        wiersze=(
            dekretacja.WierszSchematu(
                rola="srodki_pieniezne", strona="Wn", zrodlo="brutto", konto="130"
            ),
            dekretacja.WierszSchematu(
                rola="przychod", strona="Ma", zrodlo="brutto", konto="760"
            ),
        ),
    )
    pozycje = dekretacja.zbuduj_pozycje(wlasny, _kwoty(brutto="500.00", netto="0.00", vat="0.00"))
    assert [(p.konto_numer, p.strona, p.kwota) for p in pozycje] == [
        ("130", "Wn", Decimal("500.00")),
        ("760", "Ma", Decimal("500.00")),
    ]


def test_podstawienie_konta_wygrywa_nad_numerem_ze_schematu():
    """Spółka handlowa księguje przychód na 701, nie 700 — i ma to
    zrobić bez czekania na nową wersję programu."""
    pozycje = dekretacja.zbuduj_pozycje(
        dekretacja.schemat("sprzedaz_krajowa"),
        _kwoty(),
        konta={"przychod": "701"},
        nip=_NIP_KONTRAHENTA,
    )
    assert [p.konto_numer for p in pozycje] == [_KONTO_ODBIORCY, "701", "221"]


def test_wiersz_o_kwocie_zerowej_wypada_zamiast_zapisu_na_zero():
    """Faktura zwolniona z VAT ma `vat = 0,00`, a `CHECK (kwota_grosze
    <> 0)` migracji 0033 odmawia zapisu na zero. Brutto równa się wtedy
    netto, więc dekret zostaje zbilansowany."""
    pozycje = dekretacja.zbuduj_pozycje(
        dekretacja.schemat("sprzedaz_krajowa"),
        _kwoty(netto="1000.00", vat="0.00", brutto="1000.00"),
        nip=_NIP_KONTRAHENTA,
    )
    assert [p.konto_numer for p in pozycje] == [_KONTO_ODBIORCY, "700"]


def test_brutto_niezgodne_z_netto_i_vat_odmawia_komunikatem_o_dokumencie():
    """Komunikat ma mówić o FAKTURZE (netto, VAT, brutto), nie o sumach
    Wn i Ma — dla kogoś, kto trzyma dokument w ręku, to nie jest ta sama
    informacja."""
    with pytest.raises(KsiegiError) as blad:
        dekretacja.zbuduj_pozycje(
            dekretacja.schemat("sprzedaz_krajowa"),
            _kwoty(netto="1000.00", vat="230.00", brutto="1230.01"),
            nip=_NIP_KONTRAHENTA,
        )
    assert blad.value.kod == "ksiegi.dokument_niespojny"
    tekst = str(blad.value)
    assert "1230.01" in tekst and "brutto" in tekst


def test_zakup_bez_wskazanego_konta_kosztu_odmawia():
    with pytest.raises(KsiegiError) as blad:
        dekretacja.zbuduj_pozycje(
            dekretacja.schemat("zakup_krajowy"), _kwoty(), nip=_NIP_KONTRAHENTA
        )
    assert blad.value.kod == "ksiegi.konto_roli_niewskazane"
    assert "koszt" in str(blad.value)


def test_analityka_bez_nipu_odmawia():
    with pytest.raises(KsiegiError) as exc:
        dekretacja.zbuduj_pozycje(dekretacja.schemat("sprzedaz_krajowa"), _kwoty())
    assert exc.value.kod == "ksiegi.kontrahent_niewskazany"


# --- dekret z faktury ---


def test_kwoty_dekretu_sa_kwotami_faktury_co_do_grosza(conn: sqlite3.Connection):
    wynik = _zadekretuj_sprzedaz(conn)
    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert [(p.konto_numer, p.strona, p.kwota) for p in zapisy] == [
        (_KONTO_ODBIORCY, "Wn", Decimal("1230.00")),
        ("700", "Ma", Decimal("1000.00")),
        ("221", "Ma", Decimal("230.00")),
    ]


def test_dekret_z_faktury_jest_zatwierdzony_i_zbilansowany(conn: sqlite3.Connection):
    wynik = _zadekretuj_sprzedaz(conn)
    wiersz = ksiegi_dziennik.dekret(conn, wynik.dekret_id)
    assert wiersz is not None and wiersz["status"] == "zatwierdzony"
    saldo = conn.execute(
        "SELECT SUM(CASE strona WHEN 'Wn' THEN kwota_grosze ELSE -kwota_grosze END)"
        " FROM zapis WHERE dekret_id = ?",
        (wynik.dekret_id,),
    ).fetchone()[0]
    assert saldo == 0


def test_rozrachunek_otwiera_sie_na_koncie_analitycznym_kontrahenta(
    conn: sqlite3.Connection,
):
    """Kotwica: należność wisi na `200.<NIP>`, a nie na `200`.
    Konto syntetyczne bez analityki nie wskazuje kontrahenta, więc
    rozrachunku na nim nie da się ani rozliczyć, ani zawiekować."""
    wynik = _zadekretuj_sprzedaz(conn)
    assert wynik.konto_rozrachunkowe == _KONTO_ODBIORCY
    assert wynik.rozrachunek_id is not None
    otwarty = rozrachunki.rozrachunek(conn, wynik.rozrachunek_id)
    assert otwarty.konto_numer == _KONTO_ODBIORCY
    assert otwarty.kontrahent_nip == _NIP_KONTRAHENTA
    assert otwarty.rodzaj == "naleznosc"
    assert otwarty.kwota == Decimal("1230.00")
    assert otwarty.termin == _TERMIN


def test_konto_analityczne_powstaje_z_nazwa_kontrahenta(conn: sqlite3.Connection):
    _zadekretuj_sprzedaz(conn)
    konto = plan_kont.konto(conn, _KONTO_ODBIORCY)
    assert konto is not None
    assert konto.nazwa == "Odbiorca sp. z o.o."
    assert konto.numer_nadrzedny == "200"


def test_zakup_otwiera_zobowiazanie_na_koncie_dostawcy(conn: sqlite3.Connection):
    wynik = dekretacja.zadekretuj(
        conn,
        wzor=dekretacja.schemat("zakup_krajowy"),
        kwoty=_kwoty(),
        data_operacji=_SPRZEDAZ,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Faktura zakupu 7/2027",
        nip=_NIP_KONTRAHENTA,
        nazwa_kontrahenta="Dostawca sp. j.",
        termin=_TERMIN,
        konta={"koszt": "402"},
    )
    assert wynik.konto_rozrachunkowe == _KONTO_DOSTAWCY
    assert wynik.rozrachunek_id is not None
    otwarty = rozrachunki.rozrachunek(conn, wynik.rozrachunek_id)
    assert otwarty.rodzaj == "zobowiazanie"
    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert [(p.konto_numer, p.strona) for p in zapisy] == [
        ("402", "Wn"),
        ("222", "Wn"),
        (_KONTO_DOSTAWCY, "Ma"),
    ]


def test_bez_terminu_schemat_otwierajacy_rozrachunek_odmawia(conn: sqlite3.Connection):
    """Termin nie jest faktem księgowym — dziennik go nie zna. Bez niego
    nie ma wiekowania, bo „po terminie" nie ma miary."""
    with pytest.raises(KsiegiError) as exc:
        _zadekretuj_sprzedaz(conn, termin=None)
    assert exc.value.kod == "ksiegi.termin_niewskazany"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_faktura_niespojna_nie_zostawia_ani_jednego_wiersza(conn: sqlite3.Connection):
    """Odmowa PRZED zapisem, tak jak przy dekrecie niezbilansowanym —
    dekret roboczy pozostawiony po nieudanej dekretacji zajmowałby numer
    w dzienniku bez treści."""
    with pytest.raises(KsiegiError) as exc:
        _zadekretuj_sprzedaz(conn, kwoty=_kwoty(brutto="1300.00"))
    assert exc.value.kod == "ksiegi.dokument_niespojny"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == 0


# --- most dokument -> dekret ---


def test_most_wskazuje_dekret_po_dokumencie(conn: sqlite3.Connection):
    dokument_id = _dowod(conn)
    wynik = _zadekretuj_sprzedaz(conn, dokument_id=dokument_id)
    znaleziony = dekretacja.dekret_dokumentu(conn, dokument_id)
    assert znaleziony is not None
    assert int(znaleziony["id"]) == wynik.dekret_id


def test_drugi_dekret_tego_samego_dokumentu_odmawia(conn: sqlite3.Connection):
    """Bez tej odmowy ta sama sprzedaż weszłaby do ksiąg dwa razy, a
    zestawienie obrotów i sald dalej by się zgadzało — bo oba dekrety są
    zbilansowane."""
    dokument_id = _dowod(conn)
    _zadekretuj_sprzedaz(conn, dokument_id=dokument_id)
    with pytest.raises(KsiegiError) as exc:
        _zadekretuj_sprzedaz(conn, dokument_id=dokument_id)
    assert exc.value.kod == "ksiegi.dokument_juz_zadekretowany"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1


def test_dekret_bez_dokumentu_nie_blokuje_innych(conn: sqlite3.Connection):
    """Polecenie księgowania i storno nie mają dowodu w kartotece —
    `dokument_id IS NULL` jest stanem prawdziwym i częstym, nie brakiem
    danych."""
    _zadekretuj_sprzedaz(conn, opis="PK 1")
    _zadekretuj_sprzedaz(conn, opis="PK 2")
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 2


# --- storno przy korekcie ---


def test_storno_zeruje_saldo_i_domyka_rozrachunek(conn: sqlite3.Connection):
    """Sedno: po stornie saldo konta rozrachunkowego wraca do zera, a
    rozrachunek jest rozliczony. Rozrachunek zostawiony otwarty byłby
    długiem bez pokrycia w księdze — i rozbiłby `zgodnosc_z_ksiega`,
    jedyną kontrolę rozrachunków."""
    dokument_id = _dowod(conn)
    wynik = _zadekretuj_sprzedaz(conn, dokument_id=dokument_id)
    assert wynik.rozrachunek_id is not None

    dekretacja.stornuj_dokument(
        conn,
        dokument_id=dokument_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="Storno FV/2027/1 — błędna kwota",
    )

    po_stornie = rozrachunki.rozrachunek(conn, wynik.rozrachunek_id)
    assert po_stornie.rozliczony, "storno ma zdjąć całą kwotę rozrachunku"
    zgodnosc = rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=date(2027, 4, 30), konto_syntetyczne="200")
    assert zgodnosc.saldo_ksiegi == Decimal("0")
    zgodnosc.sprawdz()


def test_storno_nie_podbija_obrotow_konta(conn: sqlite3.Connection):
    """Storno CZERWONE: kwota ujemna po tej samej stronie. Zapis
    odwrotny po stronie przeciwnej dałby to samo saldo, ale obroty
    podbite o kwotę korekty."""
    dokument_id = _dowod(conn)
    _zadekretuj_sprzedaz(conn, dokument_id=dokument_id)
    dekretacja.stornuj_dokument(
        conn,
        dokument_id=dokument_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="Storno",
    )
    strony = conn.execute(
        "SELECT strona, kwota_grosze FROM zapis WHERE konto_numer = ? ORDER BY id",
        (_KONTO_ODBIORCY,),
    ).fetchall()
    assert [(s[0], s[1]) for s in strony] == [("Wn", 123000), ("Wn", -123000)]


def test_po_stornie_ten_sam_dokument_wolno_zadekretowac_ponownie(
    conn: sqlite3.Connection,
):
    dokument_id = _dowod(conn)
    _zadekretuj_sprzedaz(conn, dokument_id=dokument_id)
    dekretacja.stornuj_dokument(
        conn,
        dokument_id=dokument_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="Storno",
    )
    poprawiony = _zadekretuj_sprzedaz(
        conn,
        dokument_id=dokument_id,
        kwoty=_kwoty(netto="900.00", vat="207.00", brutto="1107.00"),
        opis="Faktura FV/2027/1 (korekta)",
    )
    znaleziony = dekretacja.dekret_dokumentu(conn, dokument_id)
    assert znaleziony is not None
    assert int(znaleziony["id"]) == poprawiony.dekret_id, (
        "po korekcie „który dekret księguje ten dokument” ma mieć JEDNĄ "
        "odpowiedź — dekret storna dziedziczy `dokument_id`, więc bez "
        "wykluczenia storn odpowiedzi byłyby dwie"
    )


def test_storno_dokumentu_bez_dekretu_odmawia(conn: sqlite3.Connection):
    dokument_id = _dowod(conn)
    with pytest.raises(KsiegiError) as exc:
        dekretacja.stornuj_dokument(
            conn,
            dokument_id=dokument_id,
            data_zaksiegowania=date(2027, 4, 1),
            opis="Storno bez dekretu",
        )
    assert exc.value.kod == "ksiegi.dokument_bez_dekretu"


# --- storno ogólne (CLI, okno, strona) domyka rozrachunek tak jak storno dokumentu ---


def _wplata_na_odbiorce(conn: sqlite3.Connection, kwota: str) -> int:
    """Wpłata odbiorcy: Wn 130, Ma konto rozrachunkowe odbiorcy. Zwraca id zapisu po stronie Ma."""
    dekret_id = ksiegi_dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 3, 20),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Wpłata FV/2027/1",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal(kwota)),
            PozycjaDekretu(_KONTO_ODBIORCY, "Ma", Decimal(kwota)),
        ],
    )
    wiersz = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (dekret_id, _KONTO_ODBIORCY),
    ).fetchone()
    return int(wiersz[0])


def test_storno_ogolne_domyka_rozrachunek_i_pozwala_zadekretowac_ponownie(
    conn: sqlite3.Connection,
):
    """Storno przez `uslugi.ksiegi.stornuj_dekret` (ścieżka CLI, okna i strony) zdejmuje
    cały rozrachunek 1230,00 zł (1000,00 netto + 230,00 VAT). Bez domknięcia zostałby otwarty,
    a ponowna dekretacja dałaby podwójne 1230,00 zł do wiekowania."""
    dokument_id = _dowod(conn)
    wynik = _zadekretuj_sprzedaz(conn, dokument_id=dokument_id)
    assert wynik.rozrachunek_id is not None

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno dekretu sprzedaży"),
        dekret_id=wynik.dekret_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="Storno FV/2027/1",
    )

    po_stornie = rozrachunki.rozrachunek(conn, wynik.rozrachunek_id)
    assert po_stornie.rozliczony
    assert po_stornie.rozliczono == Decimal("1230.00")
    rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=date(2027, 4, 30), konto_syntetyczne="200").sprawdz()

    _zadekretuj_sprzedaz(conn, dokument_id=dokument_id, opis="Faktura FV/2027/1 (korekta)")
    wiekowanie = rozrachunki.wiekowanie(conn, na_dzien=date(2027, 4, 30), rodzaj="naleznosc")
    assert wiekowanie.razem == Decimal("1230.00"), "po stornie i ponownej dekretacji ma być jedna należność"


def test_storno_ogolne_odmawia_przy_rozliczonym_rozrachunku(conn: sqlite3.Connection):
    """Wpłata 400,00 zł już zdjęła część rozrachunku 1230,00 zł. Storno odmawia PRZED zapisem:
    bez odmowy zdjęłoby resztę i ukryło nadpłatę, a rozliczenie 400,00 zł wisiałoby na zapisie
    stornowanego dekretu."""
    dokument_id = _dowod(conn)
    wynik = _zadekretuj_sprzedaz(conn, dokument_id=dokument_id)
    rozrachunki.rozlicz(
        conn, rozrachunek_id=wynik.rozrachunek_id, zapis_id=_wplata_na_odbiorce(conn, "400.00")
    )
    dekretow_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.stornuj_dekret(
            conn,
            kontekst=kontekst_testowy("storno dekretu sprzedaży"),
            dekret_id=wynik.dekret_id,
            data_zaksiegowania=date(2027, 4, 1),
            opis="Storno FV/2027/1",
        )
    assert exc.value.kod == "ksiegi.rozrachunek_rozliczony"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekretow_przed
    assert rozrachunki.rozrachunek(conn, wynik.rozrachunek_id).rozliczono == Decimal("400.00")
    assert rozrachunki.rozrachunek(conn, wynik.rozrachunek_id).pozostalo == Decimal("830.00")


# =====================================================================
# Konto analityczne obowiązuje od początku konta nadrzędnego
# =====================================================================


def test_faktura_wczesniejsza_niz_pierwsza_dla_kontrahenta_sie_dekretuje(conn: sqlite3.Connection):
    """Konto analityczne `200.NIP` dostaje początek konta nadrzędnego (1.01.2027), a nie datę pierwszej faktury.
    Ręcznie: faktura z 5.03.2027 zakłada konto, potem faktura tego samego NIP-u z 20.02.2027 (wcześniejsza)
    musi się zadekretować. Oba dekrety powstają, a konto obowiązuje od 1.01.2027, czyli nie później niż 20.02.2027."""
    pierwsza = _zadekretuj_sprzedaz(
        conn, data_operacji=date(2027, 3, 5), data_zaksiegowania=date(2027, 3, 5), opis="FV 1/2027"
    )
    wczesniejsza = _zadekretuj_sprzedaz(
        conn, data_operacji=date(2027, 2, 20), data_zaksiegowania=date(2027, 2, 20), opis="FV 2/2027"
    )

    assert pierwsza.dekret_id != wczesniejsza.dekret_id
    assert ksiegi_dziennik.dekret(conn, wczesniejsza.dekret_id)["status"] == "zatwierdzony"
    konto = plan_kont.konto(conn, _KONTO_ODBIORCY)
    assert konto is not None
    assert konto.obowiazuje_od == _START


def test_konto_zalozone_pozniej_cofa_poczatek_przy_kolejnej_fakturze(conn: sqlite3.Connection):
    """Konto założone przed tym programem albo z datą pierwszej faktury (5.03.2027) wraca do początku konta
    nadrzędnego przy najbliższym zapewnieniu konta. Ręcznie: konto 200.NIP z 5.03.2027, faktura z 20.02.2027 ma
    zostać zapisana, a w dzienniku zdarzeń zostaje wpis z datą przed (5.03.2027) i po (1.01.2027)."""
    nadrzedne = plan_kont.konto(conn, "200")
    assert nadrzedne is not None
    plan_kont.dodaj_konto(
        conn,
        numer=_KONTO_ODBIORCY,
        nazwa="Odbiorca sp. z o.o.",
        rodzaj=nadrzedne.rodzaj,
        typ_salda=nadrzedne.typ_salda,
        obowiazuje_od=date(2027, 3, 5),
    )

    numer = rozrachunki.zapewnij_konto_rozrachunkowe(
        conn, nip=_NIP_KONTRAHENTA, obowiazuje_od=date(2027, 2, 20), nazwa="Odbiorca sp. z o.o."
    )

    assert numer == _KONTO_ODBIORCY
    konto = plan_kont.konto(conn, _KONTO_ODBIORCY)
    assert konto is not None and konto.obowiazuje_od == _START
    wpisy = core_dziennik.wpisy_encji(
        conn, encja="konto", encja_id=conn.execute("SELECT id FROM konto WHERE numer = ?", (numer,)).fetchone()[0]
    )
    poczatek = [w for w in wpisy if w["operacja"] == "zmiana_poczatku_konta"]
    assert len(poczatek) == 1
    assert json.loads(poczatek[0]["dane_przed"])["obowiazuje_od"] == "2027-03-05"
    assert json.loads(poczatek[0]["dane_po"])["obowiazuje_od"] == "2027-01-01"
