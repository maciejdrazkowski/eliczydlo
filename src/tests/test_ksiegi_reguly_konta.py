"""Reguły konta kosztu zakupu dla spółki z o.o. (`ksiegi/reguly_konta.py`).

Dane fikcyjne. Dostawca 1111111111 wystawia faktury zakupu w złotych, dekretowane na konto 402
z prawem pełnym. Druga faktura bywa stornowana, zaliczka i korekta nie są osobną decyzją o koncie.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.ksiegi import reguly_konta
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.ksiegi import PozycjaDekretu
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_rejestr_vat_model import plik_xml_zakupu
from tests.test_wycena_zobowiazan import spolka  # noqa: F401  (fixtura spółki 2027)

_NIP_DOSTAWCY = "1111111111"
_START = date(2027, 1, 1)
_TERMIN = date(2027, 3, 24)
_WYSTAWIENIE = date(2027, 3, 10)
_STORNO = date(2027, 3, 11)


def _faktura(
    conn: sqlite3.Connection,
    numer: str,
    netto: str,
    *,
    waluta: str = "PLN",
    kurs: str | None = None,
    tabela: str | None = None,
) -> int:
    """Faktura zakupu od dostawcy z dokumentem w kartotece (jak przy imporcie z KSeF)."""
    sciezka_xml = plik_xml_zakupu(conn, f"zakup-{numer.replace('/', '-')}")
    kwota = Decimal(netto)
    vat = (kwota * Decimal("0.23")).quantize(Decimal("0.01"))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, hash_sha256_ksef,
            kurs_nbp, tabela_nbp, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca sp. j.', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok')
        """,
        (
            f"KSEF-{numer}", numer, _NIP_DOSTAWCY, NIP_TESTOWY,
            _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(),
            _WYSTAWIENIE.isoformat(), float(kwota), float(vat), float(kwota + vat), waluta,
            sciezka_xml, f"hash-{numer}", kurs, tabela,
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', ?, ?, 'ksef', 'faktura_zakupu', ?)
        """,
        (numer, sciezka_xml, faktura_id),
    )
    conn.commit()
    return faktura_id


def _zakup(cfg, conn: sqlite3.Connection, faktura_id: int, *, nie_rozlicza_zaliczek: bool = False):
    """Dekretuje zakup na konto 402 z prawem pełnym; zwraca wynik dekretacji (dekret, rozrachunek).

    `nie_rozlicza_zaliczek` to decyzja, że faktura nie rozlicza nierozliczonych zaliczek dostawcy. Bez niej
    program odmawia, gdy taka zaliczka istnieje."""
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zakup na koncie 402"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        kursy_client=None,
        nie_rozlicza_zaliczek=nie_rozlicza_zaliczek,
    )
    return wynik


def _ustaw_status_vat(cfg, conn: sqlite3.Connection, status: str) -> None:
    """Status VAT spółki od 1 stycznia 2027, zapisany przez kartotekę statusu, jak w programie.

    Przy statusie czynnym kartoteka wymaga częstotliwości JPK i odpowiedzi o metodę kasową; przy innym obie pola zostają puste."""
    czynny = status == "czynny"
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("status VAT spółki"),
        obowiazuje_od=_START,
        status_vat=status,
        podstawa="reguła konta kosztu zakupu: test",
        czestotliwosc_jpk="miesieczna" if czynny else None,
        metoda_kasowa=False if czynny else None,
    )


def _liczba_regul(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM regula_konta_zakupu").fetchone()[0])


def test_historia_jednego_dostawcy(spolka):  # noqa: F811
    cfg, conn = spolka
    _zakup(cfg, conn, _faktura(conn, "FZ-HIST/1", "1000.00"))
    _zakup(cfg, conn, _faktura(conn, "FZ-HIST/2", "400.00"))

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.decyzje == frozenset({("402", "pelne", None, None)})
    assert historia.najwyzsze_netto == Decimal("1000.00")
    assert historia.liczba == 2


def test_historia_nie_podaje_zrodla_przy_prawie_pelnym(spolka):  # noqa: F811
    # Wiersz z pełnym prawem i źródłem art. 90 (proporcja 100 %) nie niesie źródła do propozycji reguły: `zapisz_regule`
    # odrzuca źródło przy prawie innym niż częściowe, więc propozycja z historii też go nie może mieć. Przed poprawką
    # historia przenosiła `art90` i reguły nie dało się zapisać.
    cfg, conn = spolka
    faktura = _faktura(conn, "FZ-ART90/1", "1000.00")
    _zakup(cfg, conn, faktura)
    conn.execute("UPDATE rejestr_vat_zakup SET podstawa_czesciowego = 'art90' WHERE faktura_zakupu_id = ?", (faktura,))
    conn.commit()

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.decyzje == frozenset({("402", "pelne", None, None)})


def test_storno_wypada_z_historii(spolka):  # noqa: F811
    cfg, conn = spolka
    _zakup(cfg, conn, _faktura(conn, "FZ-STO/1", "1000.00"))
    dekret_drugiej = _zakup(cfg, conn, _faktura(conn, "FZ-STO/2", "400.00")).dekret_id
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno drugiej faktury"),
        dekret_id=dekret_drugiej,
        data_zaksiegowania=_STORNO,
        opis="Storno drugiej faktury",
    )

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.liczba == 1
    assert historia.najwyzsze_netto == Decimal("1000.00")


@pytest.mark.parametrize("konto", ["222", "130", "700", "640"])
def test_konto_nie_na_koszt_odmawia(spolka, konto):  # noqa: F811
    _cfg, conn = spolka

    with pytest.raises(KsiegiError) as blad:
        reguly_konta.wstaw(
            conn,
            sprzedawca_nip=_NIP_DOSTAWCY,
            konto_numer=konto,
            prawo="pelne",
            proporcja=None,
            podstawa=None,
            dzien=_TERMIN,
        )

    assert blad.value.kod == "ksiegi.regula_konto"
    assert _liczba_regul(conn) == 0


def test_konto_kosztu_przechodzi_do_zapisu(spolka):  # noqa: F811
    _cfg, conn = spolka

    reguly_konta.wstaw(
        conn, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo="pelne",
        proporcja=None, podstawa=None, dzien=_TERMIN,
    )
    reguly_konta.wstaw(
        conn, sprzedawca_nip="5555555555", konto_numer="765", prawo="pelne",
        proporcja=None, podstawa=None, dzien=_TERMIN,
    )

    assert sorted(reguly_konta.reguly(conn)) == [_NIP_DOSTAWCY, "5555555555"]


def test_dodaj_i_usun_zapisuja_dziennik(spolka, monkeypatch):  # noqa: F811
    cfg, conn = spolka
    kontekst = kontekst_testowy("reguła konta kosztu")
    # Usługa bierze dzień z zegara, a konto 402 obowiązuje od 2027: dzień ustawia się jak w innych testach ksiąg.
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: _TERMIN)
    _ustaw_status_vat(cfg, conn, "czynny")
    assert uslugi_zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, _TERMIN) == "pelne"

    regula_id = uslugi_ksiegi.dodaj_regule_konta(
        cfg, conn, kontekst=kontekst, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo="pelne"
    )
    assert [r.konto_numer for r in uslugi_ksiegi.pobierz_reguly_konta(cfg, conn)] == ["402"]

    uslugi_ksiegi.usun_regule_konta(cfg, conn, kontekst=kontekst, regula_id=regula_id)
    assert uslugi_ksiegi.pobierz_reguly_konta(cfg, conn) == []

    operacje = [
        r[0]
        for r in conn.execute(
            "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'regula_konta_zakupu' ORDER BY id"
        ).fetchall()
    ]
    assert operacje == ["regula_konta_zakupu_dodana", "regula_konta_zakupu_usunieta"]


def test_druga_regula_dla_nip_odmawia(spolka):  # noqa: F811
    _cfg, conn = spolka
    reguly_konta.wstaw(
        conn, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo="pelne",
        proporcja=None, podstawa=None, dzien=_TERMIN,
    )

    with pytest.raises(KsiegiError) as blad:
        reguly_konta.wstaw(
            conn, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="765", prawo="pelne",
            proporcja=None, podstawa=None, dzien=_TERMIN,
        )

    assert blad.value.kod == "ksiegi.regula_istnieje"
    assert reguly_konta.reguly(conn)[_NIP_DOSTAWCY].konto_numer == "402"
    assert _liczba_regul(conn) == 1


@pytest.mark.parametrize(
    ("prawo", "proporcja", "podstawa", "kod"),
    [
        ("czesciowe", None, None, "ksiegi.regula_konta_proporcja"),
        ("czesciowe", Decimal("1"), "pojazd_86a", "ksiegi.regula_konta_proporcja"),
        ("czesciowe", Decimal("0.5"), None, "ksiegi.regula_konta_podstawa"),
        ("czesciowe", Decimal("0.5"), "nieznane", "ksiegi.regula_konta_podstawa"),
        ("pelne", Decimal("0.5"), None, "ksiegi.regula_konta_proporcja_zbedna"),
        ("brak", None, "art90", "ksiegi.regula_konta_proporcja_zbedna"),
    ],
)
def test_odliczenie_czesciowe_odmawia_bez_proporcji_i_zrodla(spolka, prawo, proporcja, podstawa, kod):  # noqa: F811
    _cfg, conn = spolka

    with pytest.raises(KsiegiError) as blad:
        reguly_konta.wstaw(
            conn, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo=prawo,
            proporcja=proporcja, podstawa=podstawa, dzien=_TERMIN,
        )

    assert blad.value.kod == kod
    assert _liczba_regul(conn) == 0


def test_odliczenie_czesciowe_przyjmuje_proporcje_ze_zrodlem(spolka):  # noqa: F811
    _cfg, conn = spolka

    regula_id = reguly_konta.wstaw(
        conn, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo="czesciowe",
        proporcja=Decimal("0.5"), podstawa="pojazd_86a", dzien=_TERMIN,
    )

    regula = reguly_konta.reguly(conn)[_NIP_DOSTAWCY]
    assert regula.id == regula_id
    assert regula.proporcja == Decimal("0.5")
    assert regula.podstawa == "pojazd_86a"


def test_faktura_z_dwoma_kontami_kosztu_nie_wchodzi(spolka):  # noqa: F811
    cfg, conn = spolka
    _zakup(cfg, conn, _faktura(conn, "FZ-DWA/1", "300.00"))
    dokument_id = _zakup(cfg, conn, _faktura(conn, "FZ-DWA/2", "1000.00")).dokument_id
    # Drugi dekret na tym samym dokumencie: część kosztu idzie na 765. Faktura ma wtedy dwa konta kosztu.
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("drugie konto kosztu"),
        data_operacji=_WYSTAWIENIE,
        data_zaksiegowania=_TERMIN,
        opis="Druga część kosztu na 765",
        pozycje=[
            PozycjaDekretu(konto_numer="765", strona="Wn", kwota=Decimal("100.00")),
            PozycjaDekretu(konto_numer="130", strona="Ma", kwota=Decimal("100.00")),
        ],
        dokument_id=dokument_id,
    )

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.liczba == 1
    assert historia.najwyzsze_netto == Decimal("300.00")
    assert historia.decyzje == frozenset({("402", "pelne", None, None)})


def test_faktura_w_walucie_nie_wchodzi_do_najwyzszego_netto(spolka):  # noqa: F811
    cfg, conn = spolka
    _zakup(cfg, conn, _faktura(conn, "FZ-WAL/1", "400.00"))
    _zakup(cfg, conn, _faktura(conn, "FZ-WAL/2", "800.00", waluta="EUR", kurs="4,3000", tabela="173/A/NBP/2027"))

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.liczba == 2
    assert historia.najwyzsze_netto == Decimal("400.00")


def test_srodek_trwaly_nie_wchodzi_do_historii(spolka):  # noqa: F811
    cfg, conn = spolka
    faktura_id = _faktura(conn, "FZ-SRO/1", "1000.00")
    _zakup(cfg, conn, faktura_id)
    conn.execute("UPDATE rejestr_vat_zakup SET srodek_trwaly = 1 WHERE faktura_zakupu_id = ?", (faktura_id,))
    conn.commit()

    assert _NIP_DOSTAWCY not in reguly_konta.historia_sprzedawcow(conn)


def test_zaliczka_nie_wchodzi_do_historii(spolka):  # noqa: F811
    cfg, conn = spolka
    zaliczka = _zakup(cfg, conn, _faktura(conn, "FZ-ZAL/1", "1000.00"))
    assert zaliczka.rozrachunek_id is not None
    # Zaliczka dekretowana na koncie kosztu 402 (zespół 4), ale to nie decyzja o koszcie: wiersz zaliczki
    # w `zaliczka_zakupu` odsiewa ją z historii.
    conn.execute(
        "INSERT INTO zaliczka_zakupu (faktura_zakupu_id, dekret_id, rozrachunek_id, konto_zaliczek, "
        "prawo_do_odliczenia, proporcja, srodek_trwaly) VALUES (?, ?, ?, '402', 'pelne', NULL, 0)",
        (zaliczka.faktura_id, zaliczka.dekret_id, zaliczka.rozrachunek_id),
    )
    conn.commit()
    _zakup(cfg, conn, _faktura(conn, "FZ-ZAL/2", "400.00"), nie_rozlicza_zaliczek=True)

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.liczba == 1
    assert historia.najwyzsze_netto == Decimal("400.00")


def test_korekta_nie_wchodzi_do_historii(spolka):  # noqa: F811
    cfg, conn = spolka
    korekta_id = _faktura(conn, "FZ-KOR/1", "1000.00")
    _zakup(cfg, conn, korekta_id)
    # Faktura korygująca z KSeF: korekta nie jest osobną decyzją o koncie, więc nie wchodzi do historii.
    conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR' WHERE id = ?", (korekta_id,))
    conn.commit()
    _zakup(cfg, conn, _faktura(conn, "FZ-KOR/2", "400.00"))

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.liczba == 1
    assert historia.najwyzsze_netto == Decimal("400.00")


def test_spolka_zwolniona_przyjmuje_tylko_brak(spolka, monkeypatch):  # noqa: F811
    cfg, conn = spolka
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: _TERMIN)
    _ustaw_status_vat(cfg, conn, "zwolniony")
    # Warunek testu: spółka na zwolnieniu ma prawo `brak` (art. 88 ust. 4 ustawy o VAT).
    assert uslugi_zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, _TERMIN) == "brak"
    kontekst = kontekst_testowy("reguła konta zwolnionej spółki")

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.dodaj_regule_konta(
            cfg, conn, kontekst=kontekst, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo="pelne"
        )

    assert blad.value.kod == "ksiegi.regula_konta_odliczenie"
    assert _liczba_regul(conn) == 0

    regula_id = uslugi_ksiegi.dodaj_regule_konta(
        cfg, conn, kontekst=kontekst, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo="brak"
    )

    assert reguly_konta.reguly(conn)[_NIP_DOSTAWCY].id == regula_id
