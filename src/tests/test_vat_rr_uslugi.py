"""Faktura VAT RR w usłudze: wystawienie (koszt netto w KPiR), zapłata (rejestr VAT, zwrot w KPiR) i JPK_V7M.

Kwoty policzone ręcznie z przepisu: zakup 10 t zboża po 1000 zł netto (10 000 zł), zwrot 7 % = 700 zł
(art. 146ef ust. 1 pkt 3 ustawy o VAT, stawka w rejestrze), wartość z zwrotem 10 700 zł.

Koszt netto idzie do KPiR w dniu wystawienia (art. 22 ust. 6b PIT). Zwrot idzie do rejestru VAT
w miesiącu zapłaty, gdy są warunki art. 116 ust. 6 (także w następnym roku). Gdy warunków nie ma,
zwrot idzie w koszt KPiR w miesiącu wystawienia (art. 23 ust. 1 pkt 43 lit. a PIT)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from lxml import etree
from reportlab.platypus import Paragraph, Table

from eliczydlo.jpk.dane import KorektyZakupu
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.faktury import rr_pdf
from eliczydlo.jpk import pkpir, v7m
from eliczydlo.uslugi import prawo_odliczenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import vat_rr as dom
from eliczydlo.uslugi import kontrahenci, vat_kasowy, vat_rr
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config

RACHUNEK_ROLNIKA = "10203040506070809010111213"
INNY_RACHUNEK = "99203040506070809010111213"
PESEL_ROLNIKA = "44051401458"
NIP_ROLNIKA = "1234563218"


@pytest.fixture
def cfg(tmp_path):
    plik = _zapisz_config(tmp_path)
    # Adres siedziby jest wymagany na wydruku faktury RR; program bez niego odmawia, nie zgaduje.
    tekst = plik.read_text(encoding="utf-8")
    tekst = tekst.replace("[firma]\n", '[firma]\nadres = "ul. Testowa 1, 00-001 Testowo"\n', 1)
    # Wystawienie RR wymaga VAT czynnego (art. 116 ust. 1 ustawy o VAT); domyślny config mówi niezarejestrowany.
    tekst = tekst.replace("[dzialalnosc]\n", '[dzialalnosc]\nstatus_vat = "czynny"\n', 1)
    plik.write_text(tekst, encoding="utf-8")
    return core_config.wczytaj(sciezka_config=plik)


def _cfg_ze_statusem(tmp_path, status: str):
    plik = _zapisz_config(tmp_path)
    tekst = plik.read_text(encoding="utf-8").replace("[dzialalnosc]\n", f'[dzialalnosc]\nstatus_vat = "{status}"\n', 1)
    plik.write_text(tekst, encoding="utf-8")
    return core_config.wczytaj(sciezka_config=plik)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    for rok in (2023, 2024, 2026, 2027):
        kpir_model.zapisz_remanent_poczatkowy(
            polaczenie, rok=rok, data_spisu=date(rok, 1, 4), wartosc=Decimal("0")
        )
    yield polaczenie
    polaczenie.close()


@pytest.fixture(autouse=True)
def _zegar_po_zaplatach_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapłaty RR z 2027 r. są z przyszłości dla zegara CI (2026 r.), więc zegar programu stoi po nich.
    Odmowę zapłaty z przyszłości sprawdza `test_zaplata_z_przyszlosci_odmawia_przed_zapisem`, który ustawia zegar sam."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: faktura VAT RR")


def _rolnik(
    conn: sqlite3.Connection,
    *,
    rachunek: str | None = RACHUNEK_ROLNIKA,
    wskazany: bool = False,
    nip: str | None = None,
) -> int:
    return vat_rr.dodaj_rolnika(
        conn,
        kontekst=_kontekst(),
        nazwa="Jan Kowalski",
        adres="Wieś 1, 00-001 Wieś",
        pesel=PESEL_ROLNIKA,
        nip=nip,
        rachunek=rachunek,
        data_oswiadczenia=date(2027, 1, 2),
        wskazany_w_ksef=wskazany,
    )


def _wystaw(cfg, conn, rolnik_id: int, **zmiany):
    dane = dict(
        rolnik_id=rolnik_id,
        data_nabycia=date(2027, 4, 15),
        data_wystawienia=date(2027, 4, 15),
        produkt="Pszenica konsumpcyjna",
        klasa_jakosc="klasa I",
        jednostka="t",
        ilosc="10",
        cena="1000",
        zwiazane_z_dostawa=True,
        dostawa_ciagla=False,
    )
    dane.update(zmiany)
    return vat_rr.wystaw_fakture(cfg, conn, kontekst=_kontekst(), **dane)


def test_wystaw_bez_klasy_lub_jakosci_odmawia_przed_numerem(cfg, conn):
    # Art. 116 ust. 2 pkt 6 ustawy o VAT: oznaczenie klasy albo jakości jest elementem faktury RR.
    # Pusta klasa to odmowa przed rezerwacją numeru, bez wiersza w serii RR.
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError, match="klasa lub jakość produktu"):
        _wystaw(cfg, conn, rolnik_id, klasa_jakosc="   ")
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0


def test_wydruk_rr_niesie_klase_zapisana_przy_wystawieniu(cfg, conn, monkeypatch):
    # Klasa z wiersza faktury trafia na wydruk (DaneRR), a nie zostaje w bazie bez śladu na papierze.
    rolnik_id = _rolnik(conn)
    wystawiona = _wystaw(cfg, conn, rolnik_id, klasa_jakosc="klasa I")
    zapisane = []
    monkeypatch.setattr(rr_pdf, "zbuduj_pdf", lambda dane, sciezka: zapisane.append(dane) or sciezka)
    vat_rr.pdf(cfg, conn, faktura_rr_id=wystawiona.id)
    assert zapisane[0].klasa_jakosc == "klasa I"


def test_wydruk_rr_niesie_kazdy_element_z_art_116(cfg, conn, monkeypatch):
    """Test sprawdza treść na papierze, a nie nazwę pliku ani nagłówek %PDF. Każdy
    element z art. 116 ust. 2 i 3 ustawy o VAT musi się na wydruku znaleźć, bo bez
    niego faktura RR jest nieważna. Wartości liczone ręcznie: 10 t × 1000,00 zł =
    10000,00 zł netto; zwrot 7 % = 700,00 zł; należność 10700,00 zł, słownie
    „dziesięć tysięcy siedemset złotych 00/100”."""
    from reportlab.platypus import Paragraph

    teksty: list[str] = []

    class PrzechwyconyAkapit(Paragraph):
        def __init__(self, tekst, styl, *args, **kwargs):
            teksty.append(tekst)
            super().__init__(tekst, styl, *args, **kwargs)

    monkeypatch.setattr(rr_pdf, "Paragraph", PrzechwyconyAkapit)
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)

    vat_rr.pdf(cfg, conn, faktura_rr_id=wynik.id)

    oczekiwane = [
        "Faktura VAT RR nr RR/2027/0001",
        "Data nabycia: 2027-04-15   Data wystawienia: 2027-04-15",
        f"Jan Kowalski, Wieś 1, 00-001 Wieś, PESEL {PESEL_ROLNIKA}",
        f"{cfg.firma_nazwa}, {cfg.firma_adres}, NIP {cfg.firma_nip}",
        "Pszenica konsumpcyjna",
        "klasa I",
        "t",
        "10000.00",
        "7 %",
        "700.00",
        "10700.00",
        "Należność ogółem wraz z kwotą zryczałtowanego zwrotu podatku: 10700.00 zł, "
        "słownie: dziesięć tysięcy siedemset złotych 00/100.",
        rr_pdf.OSWIADCZENIE_ROLNIKA,
        "Zapłata: przelewem dnia 2027-04-20 na rachunek 10203040506070809010111213.",
    ]
    for element in oczekiwane:
        assert element in teksty, element


def _zaplac(cfg, conn, faktura_rr_id: int, **zmiany):
    dane = dict(
        faktura_rr_id=faktura_rr_id,
        data_zaplaty=date(2027, 4, 20),
        forma="przelew",
        rachunek=RACHUNEK_ROLNIKA,
        tytul_przelewu=dom.tytul_podpowiedz("RR/2027/0001", date(2027, 4, 15)),
    )
    dane.update(zmiany)
    return vat_rr.zaplac_fakture(cfg, conn, kontekst=_kontekst(), **dane)


def _zamknij_miesiac(conn: sqlite3.Connection, okres: str) -> None:
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES (?)", (okres,))


def _rejestr(conn: sqlite3.Connection, numer: str) -> list[tuple]:
    return [
        tuple(w)
        for w in conn.execute(
            "SELECT r.okres, r.dokument_zakupu, r.prawo_do_odliczenia, r.k_42, r.k_43, r.bfk, r.dowod_zakupu "
            "FROM rejestr_vat_zakup r JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id WHERE f.numer_faktury = ?",
            (numer,),
        ).fetchall()
    ]


def _kpir_koszt(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    return sum((Decimal(w[0]) for w in conn.execute(
        "SELECT kol12_zakup_towarow FROM kpir_wpis WHERE miesiac = ?", (miesiac,)
    ).fetchall()), Decimal("0"))


def _zakup_wiersze(xml: bytes) -> list[dict[str, str | None]]:
    korzen = etree.fromstring(xml)
    wynik = []
    for wiersz in korzen.iter():
        if etree.QName(wiersz).localname == "ZakupWiersz":
            wynik.append({etree.QName(c).localname: c.text for c in wiersz})
    return wynik


def _jpk(conn, cfg, okres: str) -> bytes:
    _zapisz_nadwyzke_otwarcia_testu(conn, okres, Decimal("0"))
    return v7m.generuj(conn, cfg, okres, data_wytworzenia=datetime(2027, 5, 25, 8, 0, 0)).xml_bytes


def _wiersze_rr(xml: bytes) -> list[dict[str, str | None]]:
    return [w for w in _zakup_wiersze(xml) if w.get("DokumentZakupu") == "VAT_RR"]


def test_przypadek_1_zaplata_w_miesiacu_wystawienia_z_tytulem_daje_odliczenie_700_zl(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    assert wynik.numer == "RR/2027/0001"
    assert wynik.kwota_zwrotu == Decimal("700.00")
    assert wynik.wartosc_brutto == Decimal("10700.00")
    # Koszt netto idzie do KPiR w dniu wystawienia, zanim jest zapłata.
    assert wynik.koszt_kpir == Decimal("10000.00")
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")

    zaplata = _zaplac(cfg, conn, wynik.id)

    assert zaplata.ma_prawo_odliczenia
    assert zaplata.okres_vat == "2027-04"
    assert zaplata.zwrot_kpir_wpis_id is None
    assert zaplata.zwrot_w_kpir is None
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "10000.00", "700.00", 1, "RR/2027/0001")]
    # Odliczenie zwrotu zastępuje wpis w koszcie: KPiR zostaje z samym netto.
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")

    wiersze = _wiersze_rr(_jpk(conn, cfg, "2027-04"))
    assert len(wiersze) == 1
    assert wiersze[0]["K_42"] == "10000.00"
    assert wiersze[0]["K_43"] == "700.00"
    # VAT RR wystawiony poza KSeF to dowód inny niż faktura (MF, tabela dla zakupów): DI, nie BFK.
    assert wiersze[0]["DI"] == "1"
    assert wiersze[0].get("BFK") is None
    assert wiersze[0]["DowodZakupu"] == "RR/2027/0001"


def test_przypadek_2_zaplata_gotowka_zwrot_idzie_w_koszt_kpir_w_miesiacu_wystawienia(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)

    zaplata = _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None)

    assert not zaplata.ma_prawo_odliczenia
    assert "art. 116 ust. 6 pkt 2" in zaplata.powod
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "brak", None, None, 1, "RR/2027/0001")]
    # Bez odliczenia zwrot jest kosztem: netto 10 000 zł z wystawienia plus zwrot 700 zł w tym samym miesiącu.
    assert zaplata.zwrot_w_kpir == Decimal("700.00")
    assert _kpir_koszt(conn, "2027-04") == Decimal("10700.00")
    kwota = conn.execute(
        "SELECT kwota FROM zaplata_bez_rachunku z JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id "
        "WHERE f.numer_faktury = ?",
        ("RR/2027/0001",),
    ).fetchone()
    assert Decimal(kwota[0]) == Decimal("10700.00")
    wiersze = _wiersze_rr(_jpk(conn, cfg, "2027-04"))
    assert all("K_42" not in w and "K_43" not in w for w in wiersze)


def _wiersze_pkpir_rr(conn: sqlite3.Connection, cfg) -> list[pkpir.WierszPKPIR]:
    """Wiersze KPiR z faktury RR tak, jak trafiają do JPK_PKPiR (K_4A/B z kol. 5, K_5A/B, opis)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute("SELECT * FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' ORDER BY lp").fetchall()
    return [pkpir._wiersz_pkpir(conn, cfg, w) for w in wiersze]


@pytest.mark.parametrize("nip", [None, NIP_ROLNIKA], ids=["bez_nip", "z_nip"])
def test_zwrot_rr_w_jpk_pkpir_ma_dane_rolnika_a_nie_firmy_i_nie_import_uslug(cfg, conn, nip):
    """Netto z wystawienia i zwrot bez odliczenia to dwa wiersze KPiR z jednej faktury. Oba mają w JPK
    K_5A i K_5B rolnika (z NIP-em i bez), a opis nie może mówić o imporcie usług."""
    rolnik_id = _rolnik(conn, nip=nip)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None)

    wiersze = _wiersze_pkpir_rr(conn, cfg)

    assert len(wiersze) == 2
    for wiersz in wiersze:
        assert wiersz.kol6_nazwa == "Jan Kowalski"
        assert wiersz.kol7_adres == "Wieś 1, 00-001 Wieś"
        assert wiersz.kol5_id_podatkowy_kraj == (f"PL{nip}" if nip else None)
        assert "Import usług" not in wiersz.kol8_opis
    assert wiersze[0].kol8_opis.startswith("Zakup od rolnika")
    assert wiersze[1].kol8_opis.startswith("Zwrot zryczałtowany")


def test_faktura_rr_zaplacona_przed_0244_ma_dane_rolnika_w_pkpir(cfg, conn):
    """Faktura zapłacona przed migracją 0244 ma tylko `faktura_zakupu_id`, a `faktura_zakupu_wystawienia_id`
    jest pusta. Jej wpisy KPiR wiszą na tym samym id, więc JPK_PKPiR musi znaleźć rolnika i tak samo K_5A i K_5B."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None)
    conn.execute("UPDATE faktura_rr SET faktura_zakupu_wystawienia_id = NULL WHERE id = ?", (wynik.id,))
    conn.commit()

    wiersze = _wiersze_pkpir_rr(conn, cfg)

    assert len(wiersze) == 2
    for wiersz in wiersze:
        assert wiersz.kol6_nazwa == "Jan Kowalski"
        assert wiersz.kol7_adres == "Wieś 1, 00-001 Wieś"


def test_przypadek_3_zaplata_po_dluzszym_czasie_z_tytulem_nadal_daje_odliczenie(cfg, conn):
    """Ustawa nie wprowadza terminu zapłaty w art. 116 ust. 6, więc 20 dni po wystawieniu nie odbiera
    prawa. Zwrot wchodzi w okresie zapłaty, czyli w maju. Koszt KPiR zostaje w kwietniu."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)

    zaplata = _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2027, 5, 5))

    assert zaplata.ma_prawo_odliczenia
    assert zaplata.okres_vat == "2027-05"
    assert _rejestr(conn, "RR/2027/0001")[0][:3] == ("2027-05", "VAT_RR", "pelne")
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")
    assert _kpir_koszt(conn, "2027-05") == Decimal("0")


def test_zaplata_w_nastepnym_roku_z_tytulem_daje_zwrot_w_rejestrze_stycznia(cfg, conn):
    """Wystawienie 20.12.2026, przelew 8.01.2027 z numerem i datą faktury w tytule (art. 116 ust. 6 pkt 3).
    Koszt KPiR w grudniu 2026, K_42 10 000 i K_43 700 w JPK za 01.2027."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2026, 12, 20), data_wystawienia=date(2026, 12, 20))
    assert wynik.numer == "RR/2026/0001"
    assert _kpir_koszt(conn, "2026-12") == Decimal("10000.00")

    zaplata = _zaplac(
        cfg,
        conn,
        wynik.id,
        data_zaplaty=date(2027, 1, 8),
        tytul_przelewu="Zapłata faktury VAT RR/2026/0001 z 20.12.2026",
    )

    assert zaplata.ma_prawo_odliczenia
    assert zaplata.okres_vat == "2027-01"
    assert zaplata.zwrot_kpir_wpis_id is None
    assert _rejestr(conn, "RR/2026/0001") == [("2027-01", "VAT_RR", "pelne", "10000.00", "700.00", 1, "RR/2026/0001")]
    assert _kpir_koszt(conn, "2026-12") == Decimal("10000.00")
    assert _kpir_koszt(conn, "2027-01") == Decimal("0")
    wiersze = _wiersze_rr(_jpk(conn, cfg, "2027-01"))
    assert len(wiersze) == 1
    assert wiersze[0]["K_42"] == "10000.00"
    assert wiersze[0]["K_43"] == "700.00"
    assert wiersze[0]["DowodZakupu"] == "RR/2026/0001"


def test_zaplata_w_nastepnym_roku_bez_tytulu_zwrot_w_koszcie_grudnia(cfg, conn):
    """Ta sama zapłata bez numeru w tytule: bez odliczenia, więc zwrot 700 zł wchodzi w koszt KPiR
    w miesiącu wystawienia (grudzień 2026), a nie w styczeń."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2026, 12, 20), data_wystawienia=date(2026, 12, 20))

    zaplata = _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2027, 1, 8), tytul_przelewu="Zaliczka na zboże")

    assert not zaplata.ma_prawo_odliczenia
    assert "pkt 3" in zaplata.powod
    assert zaplata.okres_vat == "2027-01"
    assert _rejestr(conn, "RR/2026/0001") == [("2027-01", "VAT_RR", "brak", None, None, 1, "RR/2026/0001")]
    assert zaplata.zwrot_w_kpir == Decimal("700.00")
    assert _kpir_koszt(conn, "2026-12") == Decimal("10700.00")
    assert _kpir_koszt(conn, "2027-01") == Decimal("0")
    wpis = conn.execute(
        "SELECT rok, miesiac, kol12_zakup_towarow, kol16_razem_wydatki, zrodlo_typ FROM kpir_wpis WHERE id = ?",
        (zaplata.zwrot_kpir_wpis_id,),
    ).fetchone()
    assert tuple(wpis) == (2026, "2026-12", "700.00", "0", "faktura_zakupu")
    assert all("K_42" not in w and "K_43" not in w for w in _wiersze_rr(_jpk(conn, cfg, "2027-01")))


def test_zaplata_z_tytulem_o_innej_dacie_nie_daje_odliczenia(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    zaplata = _zaplac(cfg, conn, wynik.id, tytul_przelewu="Zapłata faktury VAT RR/2027/0001 z 16.04.2027")
    assert not zaplata.ma_prawo_odliczenia
    assert _rejestr(conn, "RR/2027/0001")[0][2] == "brak"


def test_zaplata_gotowka_z_tytulem_jest_odmowa(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None)
    assert blad.value.kod == "rr.tytul_przy_gotowce"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_gotowka_wpisana_osobno_na_fakture_rr_odmawia_i_zaplata_rr_zapisuje_ja_raz(cfg, conn):
    """Gotówka za fakturę VAT RR wpisana poleceniem `kontrahenci zaplata-bez-rachunku` zapisywała się i potem blokowała
    `rr zaplac --forma gotowka`, bo druga gotówka to nadpłata. Teraz polecenie odmawia i wskazuje zapłatę RR, a ta zapisuje
    gotówkę raz. Ręcznie: 10 000 zł netto + 700 zł zwrotu = 10 700 zł brutto."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    (fz_id,) = conn.execute(
        "SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (wynik.id,)
    ).fetchone()

    with pytest.raises(NieprawidloweDaneError, match="rr zaplac") as blad:
        kontrahenci.zapisz_zaplate_bez_rachunku(
            conn,
            faktura_zakupu_id=fz_id,
            data=date(2027, 4, 20),
            kwota_tekst="10700,00",
            kontekst=_kontekst(),
        )
    assert blad.value.kod == "zaplata.faktura_rr"
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0

    _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None)

    zapisane = conn.execute("SELECT kwota FROM zaplata_bez_rachunku").fetchall()
    assert [Decimal(kwota) for (kwota,) in zapisane] == [Decimal("10700")]


def test_gotowki_z_zaplaty_rr_nie_cofa_sie_osobno(cfg, conn):
    """Zapłata RR gotówką 10 700 zł zapisuje też zwrot w rejestrze VAT albo w KPiR. Cofnięcie samej gotówki zostawiłoby
    fakturę zapłaconą bez zapłaty, której nie da się wpisać ponownie, więc program odmawia, a wiersz zostaje."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None)
    (zaplata_id,) = conn.execute("SELECT id FROM zaplata_bez_rachunku").fetchone()

    with pytest.raises(NieprawidloweDaneError, match=f"rr cofnij-zaplate --id {wynik.id}") as blad:
        vat_kasowy.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), rodzaj="bez_rachunku", zaplata_id=zaplata_id)

    assert blad.value.kod == "podatki.vat_kasowy_zaplata_rr"
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1


def test_cofniecie_gotowki_rr_w_kontrahentach_odmawia_a_rr_cofnij_zaplate_cofa_calosc(cfg, conn):
    """Cofnięcie gotówki z kontrahentów zdejmowało wiersz zapłaty RR, a zwrot i odliczenie zostawało, więc potem
    `rr cofnij-zaplate` odmawiał. Teraz odmowa przychodzi przed zapisem, wiersze zostają, a `rr cofnij-zaplate`
    cofa całość. Ręcznie: 10 000 zł netto + 700 zł zwrotu = 10 700 zł w KPiR; po cofnięciu koszt 10 000 zł."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None)
    (wpis_id, fz_id) = conn.execute("SELECT id, faktura_zakupu_id FROM zaplata_bez_rachunku").fetchone()
    wiersze_przed = conn.execute("SELECT * FROM zaplata_bez_rachunku").fetchall()

    with pytest.raises(NieprawidloweDaneError, match=f"rr cofnij-zaplate --id {wynik.id}") as blad:
        kontrahenci.cofnij_zaplate_bez_rachunku(
            cfg,
            conn, faktura_zakupu_id=fz_id, wpis_id=wpis_id, powod="pomyłka", kontekst=_kontekst()
        )

    assert blad.value.kod == "zaplata.rr_cofniecie"
    assert conn.execute("SELECT * FROM zaplata_bez_rachunku").fetchall() == wiersze_przed
    assert kontrahenci.faktury_z_zaplata_bez_rachunku(conn) == ()

    vat_rr.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), faktura_rr_id=wynik.id)

    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")


def test_wystawienie_rr_z_gotowka_na_zakupie_odmawia_w_obu_drogach_cofniecia(cfg, conn):
    """Odmowa obejmuje też zakup wystawienia RR, nie tylko zapłatę: wiersz gotówki tam zdjęłaby `vat-kasowy cofnij`
    albo cofnięcie z kontrahentów. Wiersz wpisany wprost, bo droga zapisu go nie przyjmuje. Faktura nie jest zapłacona,
    więc testowana jest tylko odmowa i brak zmian w wierszach."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    (fz_wystawienia,) = conn.execute(
        "SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (wynik.id,)
    ).fetchone()
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        (fz_wystawienia, "2027-04-20", "10700"),
    )
    (wpis_id,) = conn.execute("SELECT id FROM zaplata_bez_rachunku").fetchone()

    with pytest.raises(NieprawidloweDaneError, match=f"rr cofnij-zaplate --id {wynik.id}") as blad:
        vat_kasowy.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), rodzaj="bez_rachunku", zaplata_id=wpis_id)
    assert blad.value.kod == "podatki.vat_kasowy_zaplata_rr"

    with pytest.raises(NieprawidloweDaneError, match=f"rr cofnij-zaplate --id {wynik.id}"):
        kontrahenci.cofnij_zaplate_bez_rachunku(
            cfg,
            conn, faktura_zakupu_id=fz_wystawienia, wpis_id=wpis_id, powod="pomyłka", kontekst=_kontekst()
        )

    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1
    assert kontrahenci.faktury_z_zaplata_bez_rachunku(conn) == ()


def test_rolnik_wskazany_w_ksef_blokuje_wystawienie_poza_ksef(cfg, conn):
    rolnik_id = _rolnik(conn, wskazany=True)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wystaw(cfg, conn, rolnik_id)
    assert blad.value.kod == "rr.rolnik_wskazany_w_ksef"
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0


def test_wystawienie_po_7_dniu_od_nabycia_jest_odmowa(cfg, conn):
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wystaw(cfg, conn, rolnik_id, data_wystawienia=date(2027, 4, 23))
    assert blad.value.kod == "rr.termin_wystawienia"
    # Siódmy dzień (22.04.2027) jeszcze się mieści.
    assert _wystaw(cfg, conn, rolnik_id, data_wystawienia=date(2027, 4, 22)).numer == "RR/2027/0001"


def test_brak_stawki_na_dzien_nabycia_jest_odmowa(cfg, conn):
    """Przed 1.01.2024 w rejestrze nie ma stawki zwrotu, więc program nie zgaduje."""
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2023, 5, 10), data_wystawienia=date(2023, 5, 10))
    assert blad.value.kod == "rr.brak_stawki"


def test_wystawienie_w_zamknietym_miesiacu_kpir_jest_odmowa_bez_zapisu(cfg, conn):
    """Koszt netto nie ma gdzie wejść, bo miesiąc KPiR jest zamknięty. Program odmawia przed zapisem."""
    rolnik_id = _rolnik(conn)
    _zamknij_miesiac(conn, "2026-12")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2026, 12, 20), data_wystawienia=date(2026, 12, 20))
    assert blad.value.kod == "rr.miesiac_zamkniety"
    assert "CO ZROBIĆ" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_zwrot_bez_tytulu_przy_zamknietym_miesiacu_wystawienia_jest_odmowa_bez_zapisu(cfg, conn):
    """Faktura wystawiona w grudniu, grudzień zamknięty, zapłata w styczniu bez tytułu: zwrot musi wejść
    w KPiR grudnia, więc zapłata odmawia i nic nie zapisuje."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2026, 12, 20), data_wystawienia=date(2026, 12, 20))
    _zamknij_miesiac(conn, "2026-12")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2027, 1, 8), tytul_przelewu=None)
    assert blad.value.kod == "rr.miesiac_zamkniety"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert conn.execute("SELECT data_zaplaty FROM faktura_rr WHERE id = ?", (wynik.id,)).fetchone()[0] is None


def test_zamkniety_miesiac_nie_blokuje_zaplaty_z_tytulem(cfg, conn):
    """Z tytułem zwrot jest podatkiem naliczonym w miesiącu zapłaty, więc KPiR grudnia nie jest potrzebny."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2026, 12, 20), data_wystawienia=date(2026, 12, 20))
    _zamknij_miesiac(conn, "2026-12")

    zaplata = _zaplac(
        cfg, conn, wynik.id, data_zaplaty=date(2027, 1, 8), tytul_przelewu="Zapłata faktury VAT RR/2026/0001 z 20.12.2026"
    )

    assert zaplata.ma_prawo_odliczenia
    assert _rejestr(conn, "RR/2026/0001")[0][:3] == ("2027-01", "VAT_RR", "pelne")


def test_zaplata_przed_nabyciem_jest_odmowa(cfg, conn):
    # Zapłata przed nabyciem to zaliczka, której program nie prowadzi: odmowa bez zapisu.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2027, 4, 10))
    assert blad.value.kod == "rr.zaplata_przed_nabyciem"
    assert conn.execute("SELECT data_zaplaty FROM faktura_rr WHERE id = ?", (wynik.id,)).fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_zaplata_przed_wystawieniem_z_dokumentem_zaplaty_daje_odliczenie(cfg, conn):
    # R176#4, art. 116 ust. 6 pkt 3: nabycie i przelew 15.04, faktura wystawiona 17.04 z danymi dokumentu zapłaty.
    # Tytuł z numerem faktury jeszcze nie istnieje, więc odliczenie daje dokument. Netto 10 000 zł, zwrot 700 zł:
    # rejestr dostaje K_42 10000.00 i K_43 700.00, prawo „pelne”, okres kwietniowy.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2027, 4, 15), data_wystawienia=date(2027, 4, 17))

    zaplata = _zaplac(
        cfg, conn, wynik.id, data_zaplaty=date(2027, 4, 15), tytul_przelewu=None, dokument_zaplaty="PRZ 2027/04/15 nr 12"
    )

    assert zaplata.ma_prawo_odliczenia
    assert tuple(conn.execute(
        "SELECT okres, prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = ?", ("RR/2027/0001",)
    ).fetchone()) == ("2027-04", "pelne", "10000.00", "700.00")


def test_zaplata_na_obcy_rachunek_nie_daje_odliczenia(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    zaplata = _zaplac(cfg, conn, wynik.id, rachunek=INNY_RACHUNEK)
    assert not zaplata.ma_prawo_odliczenia
    assert "nie na rachunek bankowy rolnika" in zaplata.powod
    assert _rejestr(conn, "RR/2027/0001")[0][2] == "brak"


def test_rolnik_bez_rachunku_nie_blokuje_wystawienia_ale_odbiera_odliczenie(cfg, conn):
    rolnik_id = _rolnik(conn, rachunek=None)
    wynik = _wystaw(cfg, conn, rolnik_id)
    zaplata = _zaplac(cfg, conn, wynik.id)
    assert not zaplata.ma_prawo_odliczenia


def test_druga_zaplata_tej_samej_faktury_jest_odmowa(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac(cfg, conn, wynik.id)
    assert blad.value.kod == "rr.juz_zaplacona"


def test_faktura_wystawiona_przed_wpisem_kosztu_dostaje_netto_przy_zaplacie(cfg, conn):
    """Faktura sprzed zmiany nie ma wiersza zakupu z wystawienia. Zapłata dopisuje koszt netto
    w miesiącu wystawienia i dalej działa jak zwykła zapłata."""
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    conn.execute("DELETE FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'")
    conn.execute("UPDATE faktura_rr SET faktura_zakupu_wystawienia_id = NULL WHERE id = ?", (wynik.id,))
    conn.execute("DELETE FROM faktura_zakupu")
    assert _kpir_koszt(conn, "2027-04") == Decimal("0")

    _zaplac(cfg, conn, wynik.id)

    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "10000.00", "700.00", 1, "RR/2027/0001")]


def test_nr_dostawcy_w_jpk_dla_rolnika_bez_nip_to_pesel(cfg, conn):
    """Broszura JPK_VAT z deklaracją (od 1.02.2026), pole NrDostawcy: „W przypadku faktur VAT-RR wykazuje się
    NIP lub PESEL dostawcy”, a „BRAK” tylko gdy nie ma żadnego z nich. Rolnik bez NIP ma PESEL, więc PESEL."""
    rolnik_id = _rolnik(conn, nip=None)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)
    wiersze = _wiersze_rr(_jpk(conn, cfg, "2027-04"))
    assert [w["NrDostawcy"] for w in wiersze] == [PESEL_ROLNIKA]


def test_nr_dostawcy_w_jpk_dla_rolnika_z_nip_to_nip(cfg, conn):
    """Ten sam przepis: gdy rolnik ma NIP, JPK niesie NIP (bez PESEL)."""
    rolnik_id = _rolnik(conn, nip=NIP_ROLNIKA)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)
    wiersze = _wiersze_rr(_jpk(conn, cfg, "2027-04"))
    assert [w["NrDostawcy"] for w in wiersze] == [NIP_ROLNIKA]


def test_pdf_i_lista_pokazuja_fakture_zaplate_i_podpowiedz_tytulu(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    przed = vat_rr.lista(conn, 2027)
    assert przed[0].ma_prawo_odliczenia is None
    assert przed[0].tytul_przelewu_podpowiedz == "Zapłata faktury VAT RR/2027/0001 z 15.04.2027"
    _zaplac(cfg, conn, wynik.id)
    po = vat_rr.lista(conn, 2027)
    assert po[0].ma_prawo_odliczenia is True
    assert po[0].wartosc_brutto == "10700.00"
    assert po[0].tytul_przelewu_podpowiedz is None

    sciezka = vat_rr.pdf(cfg, conn, faktura_rr_id=wynik.id)

    assert sciezka.name == "RR_2027_0001.pdf"
    assert sciezka.read_bytes().startswith(b"%PDF")


def test_faktura_rr_nie_trafia_na_liste_bialej_listy(cfg, conn):
    # Dwie faktury RR po 20 000,00 zł netto: zwrot 7 % to 1 400,00 zł, brutto 21 400,00 zł na każdą, czyli
    # powyżej 15 000 zł. Rolnik ryczałtowy nie jest podatnikiem VAT czynnym, więc art. 117ba § 1 ordynacji
    # podatkowej go nie obejmuje i faktura RR nie czeka na sprawdzenie rachunku. Bez poprawki lista ma dwie pozycje.
    rolnik_id = _rolnik(conn)
    _wystaw(cfg, conn, rolnik_id, ilosc="20", cena="1000,00")
    _wystaw(cfg, conn, rolnik_id, ilosc="20", cena="1000,00")
    assert [w.wartosc_brutto for w in vat_rr.lista(conn, 2027)] == ["21400.00", "21400.00"]
    assert kontrahenci.faktury_wymagajace_sprawdzenia(conn, prog=Decimal("15000")) == []


def test_wystaw_odmawia_gdy_podmiot_nie_jest_vat_czynny(tmp_path, conn):
    # Art. 116 ust. 1 ustawy o VAT: fakturę VAT RR wystawia podatnik VAT czynny. Odmowa przed numerem, bez wiersza.
    cfg_zwolniony = _cfg_ze_statusem(tmp_path, "niezarejestrowany")
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError, match="wymaga VAT czynnego"):
        _wystaw(cfg_zwolniony, conn, rolnik_id)
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0


def test_nabycie_sprzed_rejestracji_vat_odmawia_mimo_czynnego_dnia_wystawienia(cfg, conn):
    # Art. 116 ust. 1 ustawy o VAT: status liczy się na dzień nabycia. Firma była niezarejestrowana do 14.04.2027
    # i czynna od 15.04.2027. Nabycie 14.04, wystawienie 15.04 (w siódmym dniu od nabycia, termin 21.04): w dniu
    # wystawienia firma jest czynna, ale w dniu nabycia nie, więc faktury RR nie ma.
    for od, do, status in (
        (date(2027, 1, 1), date(2027, 4, 14), "niezarejestrowany"),
        (date(2027, 4, 15), None, "czynny"),
    ):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=od,
            obowiazuje_do=do,
            status_vat=status,
            forma_opodatkowania="liniowy",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1471",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError, match="wymaga VAT czynnego") as blad:
        _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2027, 4, 14), data_wystawienia=date(2027, 4, 15))
    assert blad.value.kod == "rr.status_vat_nie_czynny"
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0


def test_zaplata_przez_nie_czynnego_nabywce_idzie_bez_odliczenia(cfg, tmp_path, conn):
    # Wystawienie za czynnego podatnika (10 000 zł netto, zwrot 700 zł). Zapłata 20.04.2027, gdy firma nie jest
    # już VAT czynnym: zwrot nie wchodzi do odliczenia (art. 88 ust. 4), idzie w koszt KPiR z miesiąca wystawienia.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    cfg_zwolniony = _cfg_ze_statusem(tmp_path, "niezarejestrowany")
    zaplata = _zaplac(cfg_zwolniony, conn, wynik.id)
    assert zaplata.ma_prawo_odliczenia is False
    assert "art. 88 ust. 4" in zaplata.powod
    assert zaplata.zwrot_w_kpir == Decimal("700.00")
    assert tuple(conn.execute("SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup").fetchone()) == ("brak", None)


def test_wystaw_bez_wyboru_zwiazku_z_dostawa_odmawia(cfg, conn):
    # Bez wyboru tak albo nie program nie wie, czy zwrot wejdzie do odliczenia: odmowa przed numerem, bez wiersza.
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError, match="Wybierz, czy nabycie"):
        _wystaw(cfg, conn, rolnik_id, zwiazane_z_dostawa=None)
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0


def test_dostawa_ciagla_przyjmuje_fakture_do_7_dnia_nastepnego_miesiaca(cfg, conn):
    # Art. 116 ust. 5c: dostawy z marca 2027, faktura 5.04.2027. Termin to 7.04.2027, więc faktura jest w terminie.
    # Ten sam dzień nabycia bez dostawy ciągłej ma termin 8.03.2027 (ust. 5b), więc 5.04 odmawia.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2027, 3, 1), data_wystawienia=date(2027, 4, 5), dostawa_ciagla=True)
    assert wynik.numer == "RR/2027/0001"
    with pytest.raises(NieprawidloweDaneError, match="5b"):
        _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2027, 3, 1), data_wystawienia=date(2027, 4, 5), dostawa_ciagla=False)
    with pytest.raises(NieprawidloweDaneError, match="5c"):
        _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2027, 3, 1), data_wystawienia=date(2027, 4, 8), dostawa_ciagla=True)
    # Granica: 7.04.2027 jest ostatnim dniem terminu i się mieści; 8.04 odmawia (wyżej).
    assert _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2027, 3, 1), data_wystawienia=date(2027, 4, 7), dostawa_ciagla=True).numer == "RR/2027/0002"
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 2


def test_wystaw_bez_wyboru_dostawy_ciaglej_odmawia(cfg, conn):
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError, match="Wybierz, czy to dostawa ciągła"):
        _wystaw(cfg, conn, rolnik_id, dostawa_ciagla=None)
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0


def test_zaplata_bez_tytulu_z_dokumentem_zaplaty_na_fakturze_daje_odliczenie(cfg, conn):
    # Art. 116 ust. 6 pkt 3, drugi wariant: tytuł bez numeru faktury, ale na fakturze są dane dokumentu zapłaty.
    # Netto 10 000 zł, zwrot 700 zł: rejestr dostaje K_42 10000.00 i K_43 700.00 z prawem „pelne”, a nie „brak”.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)

    zaplata = _zaplac(cfg, conn, wynik.id, tytul_przelewu=None, dokument_zaplaty="PRZ 2027/04/20 nr 77")

    assert zaplata.ma_prawo_odliczenia
    assert "dane identyfikacyjne dokumentu zapłaty na fakturze" in zaplata.powod
    assert tuple(conn.execute(
        "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = ?", ("RR/2027/0001",)
    ).fetchone()) == ("pelne", "10000.00", "700.00")
    assert conn.execute("SELECT dokument_zaplaty FROM faktura_rr WHERE id = ?", (wynik.id,)).fetchone()[0] == "PRZ 2027/04/20 nr 77"


def test_gotowka_z_dokumentem_zaplaty_jest_odmowa_bez_zapisu(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None, dokument_zaplaty="PRZ 1")
    assert blad.value.kod == "rr.dokument_przy_gotowce"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert conn.execute("SELECT data_zaplaty FROM faktura_rr WHERE id = ?", (wynik.id,)).fetchone()[0] is None


def test_wydruk_rr_niesie_dokument_zaplaty_obok_daty_i_rachunku(cfg, conn, monkeypatch):
    # Drugi wariant pkt 3 działa tylko, gdy dane dokumentu są na fakturze, więc wydruk ma je w linii zapłaty.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, tytul_przelewu=None, dokument_zaplaty="PRZ 2027/04/20 nr 77")
    wydruki = []
    monkeypatch.setattr(rr_pdf, "zbuduj_pdf", lambda dane, sciezka: wydruki.append(dane) or sciezka)

    vat_rr.pdf(cfg, conn, faktura_rr_id=wynik.id)

    assert wydruki[0].zaplata == (
        f"Zapłata: przelewem dnia 2027-04-20 na rachunek {RACHUNEK_ROLNIKA}. Dokument zapłaty: PRZ 2027/04/20 nr 77."
    )


def test_zmiana_rachunku_rolnika_przed_zaplata_kieruje_zwrot_na_nowy_rachunek(cfg, conn):
    # Rolnik zmienia rachunek przed zapłatą. Przelew na nowy numer daje odliczenie: netto 10 000 zł, zwrot 700 zł
    # (art. 116 ust. 6 pkt 2). Stary rachunek byłby już odmową. Bez `zmien_rolnika` nie ma funkcji, więc test jest czerwony.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    vat_rr.zmien_rolnika(
        conn, kontekst=_kontekst(), rolnik_id=rolnik_id, adres="Wieś 2, 00-002 Wieś", rachunek=INNY_RACHUNEK, wskazany_w_ksef=False
    )

    zaplata = _zaplac(cfg, conn, wynik.id, rachunek=INNY_RACHUNEK)

    assert zaplata.ma_prawo_odliczenia
    assert tuple(conn.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = ?", ("RR/2027/0001",)
    ).fetchone()) == ("pelne", "700.00")


def test_lista_rolnikow_niesie_zapisany_rachunek(cfg, conn):
    # Okno zmiany rolnika wpisuje rachunek z listy, więc lista musi go nieść: inaczej pusty zapis kasowałby go po cichu.
    rolnik_id = _rolnik(conn)
    assert [r.rachunek for r in vat_rr.lista_rolnikow(conn) if r.id == rolnik_id] == [RACHUNEK_ROLNIKA]


def test_zmiana_rolnika_zostawia_nazwe_i_identyfikator_i_pisze_dziennik(cfg, conn):
    rolnik_id = _rolnik(conn, nip=NIP_ROLNIKA)
    vat_rr.zmien_rolnika(
        conn, kontekst=_kontekst(), rolnik_id=rolnik_id, adres="Wieś 2, 00-002 Wieś", rachunek=None, wskazany_w_ksef=False
    )

    assert tuple(conn.execute("SELECT nazwa, nip, adres, rachunek FROM rolnik_ryczaltowy WHERE id = ?", (rolnik_id,)).fetchone()) == (
        "Jan Kowalski", NIP_ROLNIKA, "Wieś 2, 00-002 Wieś", None
    )
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zmiana_rolnika_rr' AND encja = 'rolnik_ryczaltowy'"
    ).fetchone()[0] == 1


def test_nabycie_niezwiazane_z_dostawa_zostawia_zwrot_w_koszcie(cfg, conn):
    # R176#1, art. 116 ust. 6 pkt 1: nabycie niezwiązane z dostawą opodatkowaną. Zapłata przelewem z poprawnym tytułem
    # i rachunkiem daje prawo „brak”: K_42 i K_43 puste. Zwrot 700,00 zł (10 000 zł x 7 %) idzie w koszt KPiR
    # kwietnia 2027, razem z netto 10 000,00 zł, czyli 10 700,00 zł.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, zwiazane_z_dostawa=False)

    zaplata = _zaplac(cfg, conn, wynik.id)

    assert not zaplata.ma_prawo_odliczenia
    assert "niezwiązane z dostawą" in zaplata.powod
    assert _rejestr(conn, "RR/2027/0001")[0][2:5] == ("brak", None, None)
    assert [tuple(w) for w in conn.execute(
        "SELECT kol12_zakup_towarow FROM kpir_wpis WHERE kol8_opis LIKE 'Zwrot zryczałtowany%'"
    ).fetchall()] == [("700.00",)]
    assert _kpir_koszt(conn, "2027-04") == Decimal("10700.00")


def _teksty_story(elementy) -> list[str]:
    """Teksty akapitów i komórek tabel z `story` reportlaba, w kolejności rysowania (warstwa jak w test_kpir_wydruk)."""
    wynik: list[str] = []
    for element in elementy:
        if isinstance(element, Paragraph):
            wynik.append(element.getPlainText())
        elif isinstance(element, Table):
            wynik.extend(_teksty_story([komorka for wiersz in element._cellvalues for komorka in wiersz]))
        elif isinstance(element, list):
            wynik.extend(_teksty_story(element))
    return wynik


def test_wydruk_rr_niesie_oswiadczenie_rolnika_i_kwoty_z_zaplata(cfg, conn, monkeypatch):
    # R176#3, art. 116 ust. 3 ustawy o VAT: oświadczenie dostawcy w brzmieniu dosłownym. Brak czytnika PDF w projekcie,
    # więc sprawdzamy `story`, które dostaje reportlab. Netto 10 000,00 zł, stawka 7 %, zwrot 700,00 zł, brutto 10 700,00 zł.
    rolnik_id = _rolnik(conn, nip=NIP_ROLNIKA)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)
    story_wydruku: list = []
    prawdziwy_dokument = rr_pdf.SimpleDocTemplate

    class PrzechwytywanyDokument(prawdziwy_dokument):
        def build(self, story, *args, **kwargs):
            # reportlab opróżnia `story` w `build`, więc teksty bierzę przed wywołaniem
            story_wydruku.append(_teksty_story(story))
            return super().build(story, *args, **kwargs)

    monkeypatch.setattr(rr_pdf, "SimpleDocTemplate", PrzechwytywanyDokument)

    sciezka = vat_rr.pdf(cfg, conn, faktura_rr_id=wynik.id)

    assert sciezka.read_bytes().startswith(b"%PDF")
    tekst = "\n".join(story_wydruku[0])
    assert "Faktura VAT RR nr RR/2027/0001" in tekst
    assert (
        "Oświadczam, że jestem rolnikiem ryczałtowym zwolnionym od podatku od towarów i usług "
        "na podstawie art. 43 ust. 1 pkt 3 ustawy o podatku od towarów i usług."
    ) in tekst
    assert "Pszenica konsumpcyjna" in tekst
    assert "klasa I" in tekst
    assert "7 %" in tekst
    assert "10000.00" in tekst
    assert "700.00" in tekst
    assert "10700.00 zł" in tekst
    assert "Jan Kowalski" in tekst
    assert NIP_ROLNIKA in tekst
    assert cfg.firma_nip in tekst
    assert f"Zapłata: przelewem dnia 2027-04-20 na rachunek {RACHUNEK_ROLNIKA}." in tekst


def test_flaga_ksef_ustawiona_po_dodaniu_rolnika_odmawia_wystawienia_poza_ksef(cfg, conn):
    # Rolnik wskazuje nabywcę w KSeF po rejestracji: od tej chwili faktura RR idzie wyłącznie przez KSeF (art. 116 ust. 3i).
    rolnik_id = _rolnik(conn)
    vat_rr.zmien_rolnika(
        conn, kontekst=_kontekst(), rolnik_id=rolnik_id, adres="Wieś 1, 00-001 Wieś", rachunek=RACHUNEK_ROLNIKA, wskazany_w_ksef=True
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wystaw(cfg, conn, rolnik_id)
    assert blad.value.kod == "rr.rolnik_wskazany_w_ksef"
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0


def test_cofnij_zaplate_przelew_zdejmuje_odliczenie_a_ponowna_zaplata_nie_dubluje_netto(cfg, conn):
    # Ręcznie: 10 t × 1000 zł = 10 000 zł netto, zwrot 7 % = 700 zł. Zapłata z tytułem daje odliczenie 700 zł.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id)
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "10000.00", "700.00", 1, "RR/2027/0001")]

    cofniecie = vat_rr.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), faktura_rr_id=wynik.id)

    assert cofniecie.storno_kpir_wpis_id is None
    assert _rejestr(conn, "RR/2027/0001") == []
    assert tuple(conn.execute(
        "SELECT faktura_zakupu_id, data_zaplaty, forma_zaplaty, ma_prawo_odliczenia FROM faktura_rr WHERE id = ?",
        (wynik.id,),
    ).fetchone()) == (None, None, None, None)
    assert conn.execute(
        "SELECT data_zaplaty FROM faktura_zakupu WHERE id = ?", (cofniecie.faktura_zakupu_id,)
    ).fetchone()[0] is None
    # Koszt netto z dnia wystawienia zostaje w KPiR: cofnięcie zapłaty go nie rusza.
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rr_zaplata_cofnieta'"
    ).fetchone()[0] == 1

    ponownie = _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2027, 4, 22))

    assert ponownie.ma_prawo_odliczenia
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "10000.00", "700.00", 1, "RR/2027/0001")]
    # Netto nie wchodzi drugi raz: w KPiR zostaje 10 000 zł, a faktura zakupu jest jedna.
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE numer_faktury = 'RR/2027/0001'").fetchone()[0] == 1


def test_cofnij_zaplate_gotowka_stornuje_zwrot_w_koszcie_i_zdejmuje_zapis_gotowki(cfg, conn):
    # Ręcznie: zwrot bez odliczenia idzie w koszt: 10 000 zł netto + 700 zł zwrotu = 10 700 zł w KPiR.
    # Storno zwrotu (−700 zł) zostawia koszt 10 000 zł.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None)
    assert _kpir_koszt(conn, "2027-04") == Decimal("10700.00")
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1

    cofniecie = vat_rr.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), faktura_rr_id=wynik.id)

    assert cofniecie.storno_kpir_wpis_id is not None
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0
    assert _rejestr(conn, "RR/2027/0001") == []
    # Ponowna zapłata przelewem z tytułem: odliczenie, zwrot nie wraca do KPiR, koszt nadal 10 000 zł.
    ponownie = _zaplac(cfg, conn, wynik.id)
    assert ponownie.ma_prawo_odliczenia
    assert _kpir_koszt(conn, "2027-04") == Decimal("10000.00")


def test_cofnij_zaplate_przy_zamknietym_miesiacu_kpir_odmawia_bez_zmian(cfg, conn):
    # Storno zwrotu idzie w miesiąc wystawienia (kwiecień 2027). Zamknięty miesiąc odmawia przed zapisem.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    _zaplac(cfg, conn, wynik.id, forma="gotowka", rachunek=None, tytul_przelewu=None)
    _zamknij_miesiac(conn, "2027-04")

    with pytest.raises(NieprawidloweDaneError, match="zamknięty"):
        vat_rr.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), faktura_rr_id=wynik.id)

    assert conn.execute("SELECT data_zaplaty FROM faktura_rr WHERE id = ?", (wynik.id,)).fetchone()[0] == "2027-04-20"
    assert _kpir_koszt(conn, "2027-04") == Decimal("10700.00")
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1


def test_cofnij_zaplate_niezaplaconej_faktury_odmawia(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id)
    with pytest.raises(NieprawidloweDaneError, match="nie jest zapłacona"):
        vat_rr.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), faktura_rr_id=wynik.id)


def _skoryguj(cfg, conn, faktura_rr_id: int, **zmiany):
    dane = dict(
        faktura_rr_id=faktura_rr_id,
        data_wystawienia_korekty=date(2027, 4, 16),
        ilosc="1",
        cena="700",
        oczywista_omylka=True,
    )
    dane.update(zmiany)
    return vat_rr.skoryguj_fakture(cfg, conn, kontekst=_kontekst(), **dane)


def _rozlicz(cfg, conn, korekta_id: int, **zmiany):
    dane = dict(
        korekta_id=korekta_id,
        data_przeplywu=date(2027, 5, 12),
        rachunek=None,
        tytul_przelewu=None,
        dokument_zaplaty=None,
        dokument_ma_numer_korekty=False,
        dzisiaj=date(2027, 6, 1),
    )
    dane.update(zmiany)
    return vat_rr.rozlicz_korekte(cfg, conn, kontekst=_kontekst(), **dane)


def test_korekta_w_dol_przed_zaplata_zmniejsza_kpir_a_zaplata_bierze_nowe_kwoty(cfg, conn):
    # Ręcznie: 1 szt. po 7000 zł netto, zwrot 7 % = 490 zł. Korekta ceny do 700 zł: netto 700 zł, zwrot 49 zł.
    # Różnica netto −6300 zł, zwrot −441 zł. Oczywista omyłka: wpis KPiR w miesiącu wystawienia (kwiecień).
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    assert wynik.wartosc_netto == Decimal("7000.00")
    assert _kpir_koszt(conn, "2027-04") == Decimal("7000.00")

    korekta = _skoryguj(cfg, conn, wynik.id)

    assert korekta.numer == "RR/2027/0002"
    assert korekta.netto_przed == Decimal("7000.00")
    assert korekta.netto_po == Decimal("700.00")
    assert korekta.zwrot_po == Decimal("49.00")
    assert korekta.kpir_miesiac == "2027-04"
    # KPiR: 7000 − 6300 = 700 zł. Przed zapłatą rejestr VAT jeszcze nie ma wiersza.
    assert _kpir_koszt(conn, "2027-04") == Decimal("700.00")
    assert _rejestr(conn, "RR/2027/0001") == []
    assert tuple(conn.execute(
        "SELECT rodzaj, korygowana_id, wartosc_netto, kwota_zwrotu, wartosc_netto_przed, kwota_zwrotu_przed, po_zaplacie "
        "FROM faktura_rr WHERE id = ?",
        (korekta.id,),
    ).fetchone()) == ("korekta", wynik.id, "700.00", "49.00", "7000.00", "490.00", 0)

    _zaplac(cfg, conn, wynik.id)

    # Zapłata bierze nowe kwoty: K_42 700,00 i K_43 49,00, a netto w KPiR zostaje 700 zł.
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "700.00", "49.00", 1, "RR/2027/0001")]
    assert _kpir_koszt(conn, "2027-04") == Decimal("700.00")


def test_korekta_w_gore_po_zaplacie_z_odliczeniem_idzie_do_rejestru_w_okresie_doplaty(cfg, conn):
    # Ręcznie: wystawienie 1 szt. po 700 zł: netto 700 zł, zwrot 49 zł. Zapłata 20.04.2027 z odliczeniem.
    # Korekta 5.05.2027 ceny do 7000 zł: netto 7000 zł, zwrot 490 zł. Zmiana wpisuje się w KPiR w maju:
    # +6300 zł. Zwrot +441 zł idzie do rejestru w okresie dopłaty, 10.05.2027 (art. 116 ust. 6b ustawy o VAT).
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="700")
    _zaplac(cfg, conn, wynik.id)

    korekta = _skoryguj(
        cfg, conn, wynik.id, data_wystawienia_korekty=date(2027, 5, 5), cena="7000", oczywista_omylka=False,
    )
    assert _rejestr(conn, "RR/2027/0002") == []

    rozliczenie = _rozlicz(
        cfg, conn, korekta.id, data_przeplywu=date(2027, 5, 10), rachunek=RACHUNEK_ROLNIKA,
        tytul_przelewu=dom.tytul_korekty_podpowiedz("RR/2027/0002", date(2027, 5, 5)),
    )

    assert korekta.kpir_miesiac == "2027-05"
    assert rozliczenie.okres_vat == "2027-05"
    assert rozliczenie.rejestr_zakup_id is not None
    assert _kpir_koszt(conn, "2027-04") == Decimal("700.00")
    assert _kpir_koszt(conn, "2027-05") == Decimal("6300.00")
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "700.00", "49.00", 1, "RR/2027/0001")]
    assert _rejestr(conn, "RR/2027/0002") == [("2027-05", "VAT_RR", "pelne", "6300.00", "441.00", 1, "RR/2027/0002")]


def test_korekta_w_dol_po_zaplacie_w_maju_bez_kosztow_daje_przychod_6300_zl(cfg, conn):
    # Ręcznie: 1 szt. po 7000 zł netto, zwrot 490 zł, zapłata 20.04.2027 z odliczeniem.
    # Korekta 5.05.2027 ceny do 700 zł: netto −6300 zł, zwrot −441 zł. W maju nie ma kosztów, więc zmniejszenie
    # schodzi do przychodu w całości (art. 22 ust. 7d PIT): koszt 0 zł, przychód 6300 zł. Zwrot wraca do rejestru
    # w okresie zwrotu przez rolnika, 12.05.2027 (art. 116 ust. 6a pkt 1 ustawy o VAT).
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id)

    korekta = _skoryguj(
        cfg, conn, wynik.id, data_wystawienia_korekty=date(2027, 5, 5), cena="700", oczywista_omylka=False,
    )
    _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 5, 12))

    assert _kpir_koszt(conn, "2027-05") == Decimal("0")
    assert conn.execute(
        "SELECT SUM(CAST(kol10_pozostale_przychody AS REAL)) FROM kpir_wpis WHERE miesiac = '2027-05'"
    ).fetchone()[0] == 6300
    assert _kpir_koszt(conn, "2027-04") == Decimal("7000.00")
    assert _rejestr(conn, "RR/2027/0002") == [("2027-05", "VAT_RR", "pelne", "-6300.00", "-441.00", 1, "RR/2027/0002")]


def test_korekta_odmawia_bez_wyboru_i_bez_zmiany_wartosci(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    with pytest.raises(NieprawidloweDaneError, match="oczywistej omyłki"):
        _skoryguj(cfg, conn, wynik.id, oczywista_omylka=None)
    with pytest.raises(NieprawidloweDaneError, match="nie zmienia"):
        _skoryguj(cfg, conn, wynik.id, cena="7000")
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr WHERE rodzaj = 'korekta'").fetchone()[0] == 0
    assert _kpir_koszt(conn, "2027-04") == Decimal("7000.00")


def test_cofnij_zaplate_po_korekcie_wystawionej_po_zaplacie_odmawia(cfg, conn):
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id)
    _skoryguj(cfg, conn, wynik.id, data_wystawienia_korekty=date(2027, 5, 5), cena="700",
              oczywista_omylka=False)
    with pytest.raises(NieprawidloweDaneError, match="po zapłacie"):
        vat_rr.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), faktura_rr_id=wynik.id)
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "7000.00", "490.00", 1, "RR/2027/0001")]


def test_faktura_pierwotna_po_korekcie_zostaje_z_wystawienia_a_lista_i_wydruk_maja_stan_biezacy(cfg, conn, monkeypatch):
    # Ręcznie: 1 szt. po 7000 zł, zwrot 490 zł, brutto 7490 zł. Korekta ceny do 700 zł: netto 700 zł, zwrot 49 zł.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    korekta = _skoryguj(cfg, conn, wynik.id, cena="700")

    # Wiersz faktury pierwotnej zostaje z wystawienia; nowe wartości niesie tylko wiersz korekty.
    assert tuple(conn.execute(
        "SELECT ilosc, cena_jednostkowa, wartosc_netto, kwota_zwrotu, wartosc_brutto FROM faktura_rr WHERE id = ?",
        (wynik.id,),
    ).fetchone()) == ("1", "7000", "7000.00", "490.00", "7490.00")
    assert tuple(conn.execute(
        "SELECT ilosc, cena_jednostkowa, wartosc_netto, kwota_zwrotu, wartosc_brutto FROM faktura_rr WHERE id = ?",
        (korekta.id,),
    ).fetchone()) == ("1", "700", "700.00", "49.00", "749.00")

    # Wydruk pierwotnej: wartości z wystawienia, bez różnicy z korekty.
    dane: list[rr_pdf.DaneRR] = []
    monkeypatch.setattr(rr_pdf, "zbuduj_pdf", lambda d, sciezka: dane.append(d) or sciezka)
    vat_rr.pdf(cfg, conn, faktura_rr_id=wynik.id)
    assert (dane[0].tytul, dane[0].cena_jednostkowa, dane[0].wartosc_netto, dane[0].kwota_zwrotu) == (
        "Faktura VAT RR", "7000", "7000.00", "490.00",
    )
    assert dane[0].wartosc_brutto == "7490.00"

    # Lista: faktura pokazuje stan po korekcie, korekta swoje wartości i numer faktury korygowanej.
    wiersze = {w.numer: w for w in vat_rr.lista(conn)}
    assert (wiersze["RR/2027/0001"].rodzaj, wiersze["RR/2027/0001"].wartosc_netto) == ("faktura", "700.00")
    assert wiersze["RR/2027/0001"].wartosc_brutto == "749.00"
    assert wiersze["RR/2027/0001"].numer_korygowanej is None
    assert (wiersze["RR/2027/0002"].rodzaj, wiersze["RR/2027/0002"].numer_korygowanej) == ("korekta", "RR/2027/0001")
    assert wiersze["RR/2027/0002"].wartosc_netto == "700.00"


def test_druga_korekta_liczy_roznice_od_pierwszej(cfg, conn):
    # Ręcznie: 7000 zł → 700 zł (netto −6300 zł, zwrot −441 zł, KPiR kwiecień −6300 zł) → 1400 zł (netto +700 zł,
    # zwrot +49 zł, KPiR kwiecień +700 zł). Oczywista omyłka, więc obie w kwietniu. KPiR: 7000 − 6300 + 700 = 1400 zł.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    pierwsza = _skoryguj(cfg, conn, wynik.id, cena="700")
    druga = _skoryguj(cfg, conn, wynik.id, cena="1400")

    assert pierwsza.netto_po == Decimal("700.00")
    assert (druga.netto_przed, druga.zwrot_przed) == (Decimal("700.00"), Decimal("49.00"))
    assert (druga.netto_po, druga.zwrot_po) == (Decimal("1400.00"), Decimal("98.00"))
    assert _kpir_koszt(conn, "2027-04") == Decimal("1400.00")

    # Zapłata po dwóch korektach bierze stan z drugiej: K_42 1400,00 i K_43 98,00.
    _zaplac(cfg, conn, wynik.id)
    assert _rejestr(conn, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "1400.00", "98.00", 1, "RR/2027/0001")]
    assert _kpir_koszt(conn, "2027-04") == Decimal("1400.00")


def test_korekta_po_zaplacie_z_odliczeniem_jpk_nie_dubluje_ani_nie_pomija_wierszy_zakupu(cfg, conn):
    # Ręcznie: wystawienie 7000 zł netto, zwrot 490 zł, zapłata 20.04.2027 z tytułem i odliczeniem.
    # Korekta 5.05.2027 do 700 zł: netto −6300 zł, zwrot −441 zł, przepływ 12.05.2027 (zwrot od rolnika).
    # JPK kwietnia: jeden wiersz VAT_RR, K_42 7000,00 i K_43 490,00. JPK maja: jeden wiersz korekty, K_42 −6300,00 i K_43 −441,00.
    # Suma K_42 = 700,00 i K_43 = 49,00, czyli stan po korekcie, bez drugiego wiersza faktury pierwotnej w maju.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id)
    korekta = _skoryguj(cfg, conn, wynik.id, data_wystawienia_korekty=date(2027, 5, 5), cena="700",
              oczywista_omylka=False)
    _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 5, 12))

    kwiecien = _wiersze_rr(_jpk(conn, cfg, "2027-04"))
    maj = _wiersze_rr(_jpk(conn, cfg, "2027-05"))
    assert [(w["K_42"], w["K_43"]) for w in kwiecien] == [("7000.00", "490.00")]
    assert [(w["K_42"], w["K_43"]) for w in maj] == [("-6300.00", "-441.00")]
    assert Decimal(kwiecien[0]["K_42"]) + Decimal(maj[0]["K_42"]) == Decimal("700.00")
    assert Decimal(kwiecien[0]["K_43"]) + Decimal(maj[0]["K_43"]) == Decimal("49.00")


def _jpk_z_korektami(conn, cfg, okres: str, korekty: KorektyZakupu) -> bytes:
    _zapisz_nadwyzke_otwarcia_testu(conn, okres, Decimal("0"))
    return v7m.generuj(
        conn, cfg, okres, korekty=korekty, data_wytworzenia=datetime(2027, 5, 25, 8, 0, 0)
    ).xml_bytes


def _fz_wystawienia(conn: sqlite3.Connection, faktura_rr_id: int) -> int:
    return int(conn.execute(
        "SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (faktura_rr_id,)
    ).fetchone()[0])


def test_rr_bez_odliczenia_po_korekcie_wchodzi_do_p48_stanem_biezacym(cfg, conn):
    # Ręcznie: wystawienie 7000 zł netto, zwrot 490 zł. Zapłata 20.04.2027 bez tytułu, czyli bez odliczenia.
    # Korekta 5.05.2027 do 700 zł: netto 700 zł, zwrot 49 zł. Zakup dopisany do P_48 w maju (art. 91 ust. 7d):
    # VAT 49 zł zbiorczo w K_45 (WEW), P_48 49 zł. Nie 490 zł z wystawienia.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id, tytul_przelewu=None)
    _skoryguj(cfg, conn, wynik.id, data_wystawienia_korekty=date(2027, 5, 5), cena="700", oczywista_omylka=False)
    assert _rejestr(conn, "RR/2027/0001")[0][2] == "brak"

    xml = _jpk_z_korektami(conn, cfg, "2027-05", KorektyZakupu(dopisane=frozenset({_fz_wystawienia(conn, wynik.id)})))
    assert _wiersze_rr(xml) == []
    assert [w["K_45"] for w in _zakup_wiersze(xml) if w.get("DokumentZakupu") == "WEW"] == ["49.00"]
    assert b"<P_48>49</P_48>" in xml


def test_rr_bez_korekty_bez_odliczenia_daje_te_same_kwoty_co_dotad(cfg, conn):
    # Ręcznie: wystawienie 7000 zł netto, zwrot 490 zł, zapłata bez odliczenia, bez korekty.
    # Dopisany do P_48 w maju: VAT 490 zł zbiorczo w K_45 (WEW) i P_48 490 zł.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id, tytul_przelewu=None)
    assert _rejestr(conn, "RR/2027/0001")[0][2] == "brak"

    xml = _jpk_z_korektami(conn, cfg, "2027-05", KorektyZakupu(dopisane=frozenset({_fz_wystawienia(conn, wynik.id)})))
    assert _wiersze_rr(xml) == []
    assert [w["K_45"] for w in _zakup_wiersze(xml) if w.get("DokumentZakupu") == "WEW"] == ["490.00"]
    assert b"<P_48>490</P_48>" in xml


def test_netto_i_vat_zakupu_rr_po_korekcie_to_stan_biezacy(cfg, conn):
    # Ręcznie: po korekcie do 700 zł netto zwrot wynosi 49 zł. Czytniki kwot zakupu (`netto_i_vat_zakupu_pln`,
    # `kwoty_zakupu_pln`, używane przez KPiR, rejestr i korekty VAT) dają te same 700,00 i 49,00.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id, tytul_przelewu=None)
    _skoryguj(cfg, conn, wynik.id, data_wystawienia_korekty=date(2027, 5, 5), cena="700", oczywista_omylka=False)

    fz_id = _fz_wystawienia(conn, wynik.id)
    assert rv_model.netto_i_vat_zakupu_pln(conn, fz_id) == (Decimal("700.00"), Decimal("49.00"))
    assert rv_model.kwoty_zakupu_pln(conn, fz_id) == (Decimal("700.00"), Decimal("49.00"))
    # Lista zakupów roku pokazuje tę samą wartość, a nie wystawienie 7000 zł z wiersza faktury.
    wiersz = next(w for w in ksef_widok.faktury_zakupu_roku(conn, 2027) if w.id == fz_id)
    assert (wiersz.netto, wiersz.vat, wiersz.brutto) == (Decimal("700.00"), Decimal("49.00"), Decimal("749.00"))


def test_wiersze_rr_niosa_date_wplywu_dla_zaplaty_i_korekty(cfg, conn):
    # Wiersz rejestru VAT RR bez daty wpływu trafia w roku utraty zwolnienia do „Do decyzji” (naliczony_przed_utrata
    # bierze NULL za przed utratą), więc wypadałby z P_48. Faktura RR wpływa dniem wystawienia (15.04.2027), a korekta
    # dniem swojego wystawienia (5.05.2027). Bez poprawki obie daty są NULL.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _zaplac(cfg, conn, wynik.id)
    korekta = _skoryguj(cfg, conn, wynik.id, data_wystawienia_korekty=date(2027, 5, 5), cena="700", oczywista_omylka=False)
    _rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 5, 12))

    wplywy = dict(conn.execute("SELECT dowod_zakupu, data_wplywu FROM rejestr_vat_zakup WHERE dowod_zakupu LIKE 'RR/%'").fetchall())
    assert wplywy == {"RR/2027/0001": "2027-04-15", "RR/2027/0002": "2027-05-05"}


def test_zaplata_z_przyszlosci_odmawia_przed_zapisem(cfg, conn, monkeypatch):
    # Zegar 1.04.2027, przelew z 2.04.2027: odmowa zanim cokolwiek się zapisze. Faktura zostaje bez zapłaty,
    # a rejestr VAT nie dostaje wiersza, także dla formy przelew z tytułem.
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 4, 1, 10, 0, tzinfo=UTC))
    # Bramka daty zapłaty czyta dzień z `prawo_odliczenia.dzisiaj`, a fixture w conftest ustawia go na koniec 2027 r.
    monkeypatch.setattr(prawo_odliczenia, "dzisiaj", lambda: date(2027, 4, 1))
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2027, 4, 1), data_wystawienia=date(2027, 4, 1))

    with pytest.raises(NieprawidloweDaneError, match="późniejsza niż dziś") as blad:
        _zaplac(cfg, conn, wynik.id, data_zaplaty=date(2027, 4, 2))
    assert blad.value.kod == "rejestr_vat.data_zaplaty_przyszla"

    assert conn.execute("SELECT data_zaplaty FROM faktura_rr WHERE id = ?", (wynik.id,)).fetchone()[0] is None
    assert _rejestr(conn, "RR/2027/0001") == []


def test_blad_eksportu_po_zapisie_zostawia_fakture_w_bazie(cfg, conn, monkeypatch):
    # Eksport odmówił po zatwierdzeniu zapisu: wystawienie kończy się `BazaError`, a faktura zostaje w bazie.
    from eliczydlo.bledy import BazaError
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    def _zablokowany_plik(*_args, **_kwargs):
        raise PermissionError("plik zablokowany")

    monkeypatch.setattr(rv_eksport, "eksportuj_wszystko", _zablokowany_plik)
    rolnik_id = _rolnik(conn)
    with pytest.raises(BazaError) as blad:
        _wystaw(cfg, conn, rolnik_id)
    assert blad.value.kod == "eksport.po_zapisie"
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr WHERE numer = 'RR/2027/0001'").fetchone()[0] == 1


def test_wycofany_blok_nie_zostawia_w_eksporcie_faktury(cfg, conn, tmp_path):
    # Druga faktura w bloku, który się wycofuje: eksport idzie dopiero po zatwierdzeniu, więc żaden plik
    # w `eksport/` nie dostaje jej wiersza, a zatwierdzona pierwsza faktura zostaje tak, jak była zapisana.
    from eliczydlo.core.transakcja import transakcja

    rolnik_id = _rolnik(conn)
    _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="100")
    eksport_dir = cfg.sciezka("eksport")
    przed = {p.name: p.read_bytes() for p in eksport_dir.iterdir() if p.is_file()}

    with pytest.raises(RuntimeError, match="wycofaj"):
        with transakcja(conn):
            _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="200")
            raise RuntimeError("wycofaj")

    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 1
    assert {p.name: p.read_bytes() for p in eksport_dir.iterdir() if p.is_file()} == przed


def test_zaplata_po_roku_eksportuje_dziennik_zdarzen_raz(cfg, conn, monkeypatch):
    # Faktura z 30.12.2026 zapłacona gotówką 5.01.2027 bez odliczenia: zwrot idzie w KPiR grudnia 2026, a zapłata
    # w 2027. Dwa lata to jeden przebieg eksportu, czyli jeden zapis dziennika zdarzeń, nie dwa.
    from eliczydlo.core import eksport as core_eksport

    wywolania: list[tuple] = []
    oryginal = core_eksport.eksportuj_dziennik_zdarzen

    def _licznik(*args, **kwargs):
        wywolania.append(args)
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(core_eksport, "eksportuj_dziennik_zdarzen", _licznik)
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, data_nabycia=date(2026, 12, 30), data_wystawienia=date(2026, 12, 30))
    wywolania.clear()

    _zaplac(
        cfg, conn, wynik.id, data_zaplaty=date(2027, 1, 5), forma="gotowka", rachunek=None, tytul_przelewu=None,
    )

    assert len(wywolania) == 1


def test_cena_z_kropka_jako_tysiace_odmawia_a_z_przecinkiem_daje_tysiac_zl(cfg, conn):
    # „1.000” można czytać jako tysiąc albo jako jeden złoty, więc program odmawia przed numerem. Zapis „1000,00”
    # przy ilości 2 daje 2000,00 zł netto. „1.000” bez odmowy dawałoby 1 zł i 2,00 zł.
    rolnik_id = _rolnik(conn)
    with pytest.raises(NieprawidloweDaneError, match="dwa sposoby"):
        _wystaw(cfg, conn, rolnik_id, ilosc="2", cena="1.000")
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0

    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="2", cena="1000,00")
    assert wynik.wartosc_netto == Decimal("2000.00")


def test_korekta_z_cena_z_kropka_tysiace_odmawia_bez_zmiany_faktury(cfg, conn):
    # „1.000” może być tysiącem albo jednym złotym, więc korekta odmawia jak wystawienie. Faktura zostaje bez zmiany.
    rolnik_id = _rolnik(conn)
    wynik = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    with pytest.raises(NieprawidloweDaneError, match="dwa sposoby"):
        _skoryguj(cfg, conn, wynik.id, ilosc="1", cena="1.000")
    assert conn.execute("SELECT COUNT(*) FROM faktura_rr WHERE korygowana_id = ?", (wynik.id,)).fetchone()[0] == 0
    assert _kpir_koszt(conn, "2027-04") == Decimal("7000.00")


def test_kazda_funkcja_zapisu_rr_zwraca_eksport_z_plikami_na_dysku(cfg, conn):
    # Strażnik listy `eksport` w wyniku: wystaw, zapłać, skoryguj, rozlicz i cofnij oddają pliki, które są już na dysku
    # po zatwierdzeniu. Pusta lista przeszłaby po cichu, bo żaden inny test RR jej nie czyta.
    def _sprawdz(eksport):
        assert eksport
        assert all(plik.exists() for plik in eksport)

    rolnik_id = _rolnik(conn)
    wystawiona = _wystaw(cfg, conn, rolnik_id, ilosc="1", cena="7000")
    _sprawdz(wystawiona.eksport)
    zaplacona = _zaplac(cfg, conn, wystawiona.id)
    _sprawdz(zaplacona.eksport)
    korekta = _skoryguj(cfg, conn, wystawiona.id, ilosc="1", cena="700")
    _sprawdz(korekta.eksport)
    _sprawdz(_rozlicz(cfg, conn, korekta.id, data_przeplywu=date(2027, 5, 12)).eksport)

    druga = _wystaw(cfg, conn, rolnik_id, ilosc="2", cena="100")
    _sprawdz(druga.eksport)
    _sprawdz(_zaplac(cfg, conn, druga.id, tytul_przelewu=None).eksport)
    _sprawdz(vat_rr.cofnij_zaplate(cfg, conn, kontekst=_kontekst(), faktura_rr_id=druga.id).eksport)
