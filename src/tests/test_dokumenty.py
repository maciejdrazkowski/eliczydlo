"""Agregat dokumentu i wykrywanie duplikatów.

Ta sama faktura kosztowa potrafi przyjść dwiema drogami naraz: PDF-em na
maila od kontrahenta i XML-em z KSeF. Zaksięgowana dwa razy zawyża
koszty i zaniża podatek — czyli jest błędem w tę stronę, którą kontrola
znajduje. Te testy pilnują, żeby program rozróżniał duplikat PEWNY
(odmowa) od PRAWDOPODOBNEGO (przyjęcie z ostrzeżeniem)."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.bledy import DokumentyError, DuplikatDokumentuError
from eliczydlo.dokumenty import model
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot

@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

def _plik(tmp_path: Path, nazwa: str, tresc: bytes = b"<Faktura/>") -> Path:
    sciezka = tmp_path / nazwa
    sciezka.write_bytes(tresc)
    return sciezka

def _zarejestruj(conn, sciezka: Path, **kwargs):
    return uslugi_dokumenty.zarejestruj_plik(
        conn,
        sciezka,
        rodzaj=kwargs.pop("rodzaj", "faktura_zakupu"),
        kontekst=kontekst_testowy("rejestracja dokumentu"),
        **kwargs,
    )

def test_skrot_jest_taki_sam_jak_z_ksef():
    """KSeF podaje skrót jako base64 z surowego SHA-256 (`pull.py`).
    Gdyby rejestr liczył hex, faktura pobrana z KSeF i ten sam plik
    wczytany ręcznie dałyby dwa różne napisy — kolumna wyglądałaby na
    porównywalną i po cichu nią nie była."""
    from base64 import b64encode
    from hashlib import sha256

    bajty = b"<Faktura>tresc</Faktura>"
    assert model.skrot(bajty) == b64encode(sha256(bajty).digest()).decode("ascii")

def test_ten_sam_plik_drugi_raz_to_odmowa(conn, tmp_path):
    plik = _plik(tmp_path, "faktura.xml")
    pierwszy = _zarejestruj(conn, plik, numer_dokumentu="FZ/1")

    with pytest.raises(DuplikatDokumentuError) as blad:
        _zarejestruj(conn, plik, numer_dokumentu="FZ/1")

    assert blad.value.istniejacy.id == pierwszy.dokument_id
    assert "co do bajtu" in str(blad.value)
    assert "NIEZAKSIĘGOWANY" in str(blad.value), (
        "komunikat ma mówić, JAKO CO tamten dokument wszedł — inaczej "
        "właściciel nie wie, czy szukać wpisu, czy go zrobić"
    )

def test_ta_sama_kopia_pod_inna_nazwa_tez_jest_duplikatem(conn, tmp_path):
    """Duplikat rozpoznaje się po zawartości, nie po nazwie pliku.
    Kontrahent, który przysyła fakturę drugi raz, nazywa ją inaczej."""
    _zarejestruj(conn, _plik(tmp_path, "faktura.xml", b"identyczne"))

    with pytest.raises(DuplikatDokumentuError):
        _zarejestruj(conn, _plik(tmp_path, "faktura-kopia.xml", b"identyczne"))

def test_ten_sam_numer_ksef_to_odmowa_mimo_innych_bajtow(conn, tmp_path):
    """Numer KSeF nadaje Ministerstwo i jest niepowtarzalny z definicji.
    Ponowne pobranie tej samej faktury, choćby z inną białą znakową
    otoczką XML-a, jest tym samym dokumentem."""
    _zarejestruj(
        conn, _plik(tmp_path, "a.xml", b"<F/>"), nr_ksef="1111111111-20260827-AB12CD-34EF56-0A"
    )

    with pytest.raises(DuplikatDokumentuError, match="1111111111-20260827-AB12CD-34EF56-0A"):
        _zarejestruj(
            conn,
            _plik(tmp_path, "b.xml", b"<F/>  "),
            nr_ksef="1111111111-20260827-AB12CD-34EF56-0A",
        )

def test_pdf_z_maila_obok_xml_z_ksef_przechodzi_z_ostrzezeniem(conn, tmp_path):
    """Sedno rozdziału twardej odmowy od ostrzeżenia. PDF i XML tej samej
    faktury mają inne bajty i tylko jeden ma numer KSeF. Odmowa
    kasowałaby dokument, który trzeba przyjąć — więc program przyjmuje i
    mówi wprost, co go niepokoi."""
    _zarejestruj(
        conn,
        _plik(tmp_path, "z-ksef.xml", b"<F/>"),
        numer_dokumentu="FV 123/08/2026",
        kontrahent_nip="1111111111",
        nr_ksef="1111111111-20260827-AB12CD-34EF56-0A",
    )

    wynik = _zarejestruj(
        conn,
        _plik(tmp_path, "z-maila.pdf", b"%PDF-1.7"),
        numer_dokumentu="FV 123/08/2026",
        kontrahent_nip="1111111111",
    )

    assert wynik.dokument_id > 0, "dokument ma wejść, nie zostać odrzucony"
    assert len(wynik.ostrzezenia) == 1
    assert "MOŻLIWY DUPLIKAT" in wynik.ostrzezenia[0]
    assert "KSeF 1111111111-20260827-AB12CD-34EF56-0A" in wynik.ostrzezenia[0]

def test_ten_sam_numer_od_innego_kontrahenta_nie_niepokoi(conn, tmp_path):
    """Numery faktur powtarzają się między firmami na potęgę. Ostrzeżenie
    przy każdym „FV 1/2026" byłoby ostrzeżeniem, które się wyłącza."""
    _zarejestruj(
        conn,
        _plik(tmp_path, "a.xml", b"<A/>"),
        numer_dokumentu="FV 1/2026",
        kontrahent_nip="1111111111",
    )
    wynik = _zarejestruj(
        conn,
        _plik(tmp_path, "b.xml", b"<B/>"),
        numer_dokumentu="FV 1/2026",
        kontrahent_nip="2222222222",
    )
    assert wynik.ostrzezenia == ()

def test_korekta_jest_nowa_wersja_a_nie_nadpisaniem(conn, tmp_path):
    """Dokument księgowy przechowuje się pięć lat i pytanie „co dokładnie
    miałem w ręku, kiedy księgowałem" musi mieć odpowiedź także po
    korekcie."""
    pierwotny = _zarejestruj(
        conn,
        _plik(tmp_path, "faktura.xml", b"<F>100</F>"),
        numer_dokumentu="FV 7/2026",
        kontrahent_nip="1111111111",
        kwota_brutto=Decimal("1230.00"),
    )
    korekta = _zarejestruj(
        conn,
        _plik(tmp_path, "korekta.xml", b"<F>90</F>"),
        numer_dokumentu="FV 7/2026",
        kontrahent_nip="1111111111",
        kwota_brutto=Decimal("1107.00"),
        poprzednia_wersja_id=pierwotny.dokument_id,
    )

    assert korekta.ostrzezenia == (), (
        "jawnie wskazana poprzednia wersja nie jest podejrzanym duplikatem"
    )

    lancuch = uslugi_dokumenty.historia_wersji(conn, korekta.dokument_id)
    assert [d.id for d in lancuch] == [pierwotny.dokument_id, korekta.dokument_id]
    assert [d.wersja for d in lancuch] == [1, 2]
    assert lancuch[0].kwota_brutto == "1230.00", "stara wersja zostaje nietknięta"

    # Ten sam łańcuch widziany od starszego ogniwa — właściciel może
    # zacząć od dowolnego dokumentu, który akurat trzyma w ręku.
    assert [
        d.id for d in uslugi_dokumenty.historia_wersji(conn, pierwotny.dokument_id)
    ] == [pierwotny.dokument_id, korekta.dokument_id]

def test_lista_lezacych_pomija_wersje_zastapione(conn, tmp_path):
    """Dokument, po którym przyszła korekta, nie jest zaległością —
    jest historią. Gdyby wisiał na liście, właściciel zaksięgowałby go
    obok korekty."""
    pierwotny = _zarejestruj(
        conn,
        _plik(tmp_path, "faktura.xml", b"<F>100</F>"),
        numer_dokumentu="FV 7/2026",
        kontrahent_nip="1111111111",
    )
    korekta = _zarejestruj(
        conn,
        _plik(tmp_path, "korekta.xml", b"<F>90</F>"),
        numer_dokumentu="FV 7/2026",
        kontrahent_nip="1111111111",
        poprzednia_wersja_id=pierwotny.dokument_id,
    )

    lezace = uslugi_dokumenty.lezace_bez_ksiegowania(conn)
    assert [d.id for d in lezace] == [korekta.dokument_id]

def test_powiazanie_zdejmuje_dokument_z_listy_lezacych(conn, tmp_path):
    dokument = _zarejestruj(conn, _plik(tmp_path, "faktura.xml"))
    assert len(uslugi_dokumenty.lezace_bez_ksiegowania(conn)) == 1
    #: encja_id musi wskazywac na PRAWDZIWY wiersz faktura_zakupu —
    # powiaz_z_encja odmawia wiazania z encja, ktorej nie ma.
    faktura_zakupu_id = _wstaw_fakture_zakupu(conn, "KSEF-88-POWIAZ", "hash-88-powiaz")

    uslugi_dokumenty.powiaz_z_encja(
        conn,
        dokument.dokument_id,
        encja_typ="faktura_zakupu",
        encja_id=faktura_zakupu_id,
        kontekst=kontekst_testowy("zaksięgowanie"),
    )

    assert uslugi_dokumenty.lezace_bez_ksiegowania(conn) == []
    zapisany = model.po_id(conn, dokument.dokument_id)
    assert zapisany is not None and zapisany.zaksiegowany is True

@pytest.mark.parametrize(
    ("encja_typ", "rodzaj"),
    [
        ("faktura_sprzedazy", "faktura_sprzedazy"),
        ("faktura_zakupu", "faktura_zakupu"),
        ("wyciag_bankowy", "wyciag_bankowy"),
        ("srodek_trwaly", "faktura_zakupu"),
    ],
)
def test_powiazanie_z_nieistniejaca_encja_odmawia_nazwanym_bledem(conn, tmp_path, encja_typ, rodzaj):
    """: druga połowa pary z. `powiaz_z_encja` sprawdzała od 
    istnienie DOKUMENTU — nie sprawdzała istnienia ENCJI, z którą wiąże.
    Cztery `encja_typ` mieszkają w czterech różnych tabelach
    (`uslugi.dokumenty._TABELA_ENCJI`), więc to nie jest jedno
    zapytanie napisane raz — cztery osobne przypadki, nie jeden
    reprezentatywny, bo każda tabela to inny sposób, w jaki zapytanie
    mogłoby być napisane źle."""
    # Dokument ma rodzaj tej encji: inaczej odmowa typu wyprzedza odmowę o braku encji.
    dokument = _zarejestruj(conn, _plik(tmp_path, f"dok-{encja_typ}.xml"), rodzaj=rodzaj)

    with pytest.raises(
        uslugi_dokumenty.DokumentyError, match=f"{encja_typ} #999999"
    ):
        uslugi_dokumenty.powiaz_z_encja(
            conn,
            dokument.dokument_id,
            encja_typ=encja_typ,
            encja_id=999999,
            kontekst=kontekst_testowy("powiązanie z widmem"),
        )

    # Nazwany błąd, NIE zapis — dokument zostaje niezaksięgowany.
    zapisany = model.po_id(conn, dokument.dokument_id)
    assert zapisany is not None and zapisany.zaksiegowany is False

def test_nieznany_encja_typ_odmawia_value_error(conn, tmp_path):
    """`_TABELA_ENCJI` zna wyłącznie cztery wartości — piąta (spoza CHECK
    schematu) nie ma gdzie szukać istnienia, więc to `ValueError`, nie
    `DokumentyError` z kodem `dokumenty.encja_nie_istnieje` (tamten mówi „wiersza nie ma w PRAWIDŁOWEJ
    tabeli", ten mówi „nie wiadomo, w jakiej tabeli szukać")."""
    dokument = _zarejestruj(conn, _plik(tmp_path, "dok-zly-typ.xml"))

    with pytest.raises(ValueError, match="Nieznany encja_typ"):
        uslugi_dokumenty.powiaz_z_encja(
            conn,
            dokument.dokument_id,
            encja_typ="cos-innego",
            encja_id=1,
            kontekst=kontekst_testowy("powiązanie z widmem"),
        )

def test_rejestracja_zostawia_slad_w_dzienniku(conn, tmp_path):
    _zarejestruj(conn, _plik(tmp_path, "faktura.xml"))

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'dokument_zarejestrowany'"
    ).fetchone()
    assert wiersz is not None
    assert wiersz["reason"] == "rejestracja dokumentu"

def test_brak_pliku_konczy_sie_wprost(conn, tmp_path):
    with pytest.raises(FileNotFoundError):
        _zarejestruj(conn, tmp_path / "nie-ma-mnie.xml")

def _wstaw_fakture_zakupu(conn, nr_ksef: str, hash_ksef: str | None) -> int:
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto, sciezka_xml, hash_sha256_ksef,
             status_walidacji_xsd)
        VALUES (?, ?, '1111111111', 'Dostawca', '1122003017', '2026-08-20',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'PLN', '100.00', '23.00', '123.00',
                ?, ?, 'ok')
        """,
        (nr_ksef, f"FZ/{nr_ksef}", f"koszty/{nr_ksef}.xml", hash_ksef),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)

def _zastosuj_zasiew(conn) -> None:
    """Sam blok zasiewu z migracji 0019, puszczony ponownie.

    Migracja chodzi raz, na bazie, która przy tym teście jest już pusta —
    a zasiew jest napisany tak, żeby dało się go powtórzyć (`NOT
    EXISTS`). To jedyny sposób sprawdzić go na danych, nie na pustce."""
    from eliczydlo.core.db import MIGRACJE_DIR

    sql = (MIGRACJE_DIR / "0019_dokument.sql").read_text(encoding="utf-8")
    zasiew = sql[sql.index("-- Zasianie z tego"):]
    conn.executescript(zasiew)
    conn.commit()

def test_zasiew_wciaga_faktury_sprzed_agregatu(conn):
    """Bez tego rejestr startuje pusty i pierwsza pobrana faktura wygląda
    na pierwszy dokument w firmie — a wykrywanie duplikatów nie działa
    dla niczego sprzed dzisiaj."""
    faktura_id = _wstaw_fakture_zakupu(conn, "KSEF-1", "aGFzaC1qZWRlbg==")
    _zastosuj_zasiew(conn)

    dokument = model.po_nr_ksef(conn, "KSEF-1")
    assert dokument is not None
    assert dokument.encja_typ == "faktura_zakupu"
    assert dokument.encja_id == faktura_id
    assert dokument.hash_sha256 == "aGFzaC1qZWRlbg=="
    assert dokument.zrodlo == "ksef"

def test_zasiew_powtorzony_nie_dubluje(conn):
    _wstaw_fakture_zakupu(conn, "KSEF-1", "aGFzaC1qZWRlbg==")
    _zastosuj_zasiew(conn)
    _zastosuj_zasiew(conn)

    ile = conn.execute("SELECT count(*) FROM dokument").fetchone()[0]
    assert ile == 1

def test_dwie_faktury_o_tym_samym_hashu_nie_wywracaja_zasiewu(conn):
    """Dwa wiersze o identycznym skrócie są same w sobie podejrzane, ale
    migracja nie może się na nich wywrócić na indeksie UNIQUE — bo wtedy
    program nie wstaje wcale. Wchodzą bez skrótu, do obejrzenia."""
    _wstaw_fakture_zakupu(conn, "KSEF-1", "dGVuLXNhbS1oYXNo")
    _wstaw_fakture_zakupu(conn, "KSEF-2", "dGVuLXNhbS1oYXNo")

    _zastosuj_zasiew(conn)

    skroty = [
        w[0]
        for w in conn.execute("SELECT hash_sha256 FROM dokument ORDER BY nr_ksef")
    ]
    assert skroty == [None, None]
    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 2


def test_reczny_nr_ksef_w_zlym_wzorcu_odmawia_bez_wpisu(conn, tmp_path):
    """Ręczny `--nr-ksef 123` trafiłby do rejestru, a z niego do KPiR i JPK (R004#5).
    Odmowa przed zapisem: w rejestrze nie ma żadnego dokumentu."""
    plik = _plik(tmp_path, "reczny.pdf", b"%PDF-1.4 reczny")

    with pytest.raises(DokumentyError) as blad:
        _zarejestruj(conn, plik, nr_ksef="123")

    assert blad.value.kod == "dokumenty.nr_ksef"
    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 0


def test_reczny_poprawny_nr_ksef_trafia_do_rejestru(conn, tmp_path):
    wynik = _zarejestruj(
        conn, _plik(tmp_path, "z-ksef.xml"), nr_ksef="1111111111-20260701-0A1B2C-3D4E5F-01"
    )

    assert model.po_id(conn, wynik.dokument_id).nr_ksef == "1111111111-20260701-0A1B2C-3D4E5F-01"
