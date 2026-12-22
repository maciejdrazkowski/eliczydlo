"""Utrata zwolnienia podmiotowego z VAT w miesiącu przekroczenia (art. 113 ust. 5
ustawy o VAT, Dz.U. 2026 poz. 1263) — dwa skutki:

1. Naliczony VAT (p_48) miesiąca utraty: zakup z wpływem PRZED dniem utraty w
   okresie zwolnienia nie wchodzi do P_48 ani do JPK. Podstawa: art. 86 ust. 1
   („W zakresie, w jakim towary i usługi są wykorzystywane do wykonywania
   czynności opodatkowanych, podatnikowi … przysługuje prawo do obniżenia kwoty
   podatku należnego o kwotę podatku naliczonego”) oraz art. 86 ust. 10b pkt 1
   (prawo powstaje nie wcześniej niż w rozliczeniu za okres otrzymania faktury).
   Zakup z wpływem w dniu utraty albo później idzie normalnie.
2. Faktury z trybem zwolnienia art. 113, na których sprzedaż wystawiono stawką
   „zw” od dnia utraty: lista w skrzynce do korekty z VAT. Podstawa: art. 113
   ust. 5 („zwolnienie traci moc począwszy od czynności, którą przekroczono tę
   kwotę”) oraz art. 106j ust. 1 pkt 1 (faktura korygująca przy zmianie kwoty
   podatku wskazanej w fakturze).

Konfiguracja z początkiem działalności 2025-01-01: limit 240 000 zł w 2026 r.
jest pełny (art. 113 ust. 9 nie dotyczy), żeby liczby poniżej były ręczne.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import podsumowanie
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

OKRES = "2026-08"

_CONFIG = (
    "[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = \"schtasks\"\n\n"
    f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
    "[podatnik]\n"
    'imie = "Jan"\nnazwisko = "Kowalski"\n'
    'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
    "[dzialalnosc]\ndata_rozpoczecia = 2025-01-01\nstatus_vat = 'zwolniony'\n"
    '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
    'biezace = "biezace"\n'
    '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
)


@pytest.fixture
def cfg_conn(tmp_path: Path):
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(_CONFIG, encoding="utf-8", newline="\n")
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    zasiej_zbieg_tytulow(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
        adres_urzedu="ul. Testowa 1",
    )
    yield cfg, conn
    conn.close()


def _sprzedaz(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data: str,
    stawka: str,
    netto: str,
    vat: str,
    tryb_zwolniony: bool = False,
) -> None:
    """Faktura sprzedaży zasilona do rejestru. Kwoty wpisuje test."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=data, pozycje=((stawka, netto, vat),)
    )
    if tryb_zwolniony:
        conn.execute(
            "UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113' WHERE id = ?",
            (faktura_id,),
        )
        conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)


def _zakup(
    conn: sqlite3.Connection, *, numer: str, wplyw: str, netto: str, vat: str, w_rejestrze: bool = True
) -> int:
    """Faktura zakupu z prawem do odliczenia w pełni, zasilona do rejestru zakupu (chyba że
    `w_rejestrze=False`: wtedy księguje ją usługa KPiR, która sama wpisuje rejestr).
    `wplyw` to dzień otrzymania (`data_przyjecia_ksef`), od którego liczy się
    okres prawa do odliczenia (art. 86 ust. 10b pkt 1)."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml
        ) VALUES (?, ?, '1112223344', 'Dostawca Sp. z o.o.', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', 'x.xml')
        """,
        (
            f"9999999999-{wplyw.replace('-', '')}-{numer.replace('/', '')}-A1",
            numer, wplyw, wplyw, wplyw, wplyw, netto, vat,
            str(Decimal(netto) + Decimal(vat)),
        ),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    if w_rejestrze:
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    return faktura_id


def _pozycja_vat(cfg, conn: sqlite3.Connection, okres: str):
    dane = podsumowanie.dane_podsumowania(cfg, conn, okres, dzisiaj=date(2026, 9, 1))
    pozycje = [p for p in dane.zobowiazania if p.nazwa == "VAT"]
    assert len(pozycje) == 1
    return pozycje[0]


def test_zakup_przed_utrata_nie_wchodzi_do_p48_zakup_w_dniu_utraty_wchodzi(cfg_conn):
    """Liczby ręcznie. Sprzedaż sierpnia: 01.08 zw 200 000,00 zł netto (suma
    200 000); 05.08 23% netto 50 000,00 zł, VAT 11 500,00 zł (suma 250 000 >
    240 000): to dzień utraty, D = 05.08.2026. Pozycja VAT = P_38 = 11 500,00 zł.

    Zakupy sierpnia (pełne odliczenie):
    - Z1 wpływ 03.08 (przed D, w okresie zwolnienia): netto 4 000,00, VAT 920,00.
      Art. 86 ust. 1: w tym okresie nie ma czynności opodatkowanych, więc nie
      wchodzi do P_48 ani do JPK.
    - Z2 wpływ 05.08 (= D, od dnia utraty wszystko podlega VAT): netto 2 000,00,
      VAT 460,00 — wchodzi.
    - Z3 wpływ 10.08: netto 1 000,00, VAT 230,00 — wchodzi.
    P_48 = 460 + 230 = 690,00. P_51 = 11 500 − 690 = 10 810,00 zł.
    (Bez wyłączenia byłoby 11 500 − 1 610 = 9 890 zł.)"""
    cfg, conn = cfg_conn
    _sprzedaz(conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True)
    _sprzedaz(conn, numer="FV/2026/2", data="2026-08-05", stawka="23", netto="50000.00", vat="11500.00")
    z1 = _zakup(conn, numer="F/Z1", wplyw="2026-08-03", netto="4000.00", vat="920.00")
    _zakup(conn, numer="F/Z2", wplyw="2026-08-05", netto="2000.00", vat="460.00")
    _zakup(conn, numer="F/Z3", wplyw="2026-08-10", netto="1000.00", vat="230.00")

    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, OKRES)
    assert korekty.wykluczone == frozenset({z1})
    assert korekty.dopisane == frozenset()

    dane_okresu = jpk_dane.zbierz(conn, OKRES, korekty=korekty)
    assert dane_okresu.p_48_podatek_naliczony == Decimal("690")
    assert len(dane_okresu.zakup) == 2

    assert _pozycja_vat(cfg, conn, OKRES).kwota == Decimal("10810")


def test_naliczony_przed_utrata_podaje_dowod_wplyw_i_vat(cfg_conn):
    """To samo zdarzenie co wyżej: jedna pozycja wyłączona — Z1 (dowód F/Z1,
    wpływ 03.08.2026, VAT 920,00 zł = 23 % z 4 000,00 zł netto, art. 86 ust. 1).
    Skrzynka pokazuje ją w „Do decyzji” razem z sumą, a odliczenie zostaje decyzją
    właściciela (art. 91 ust. 7 i 7d)."""
    cfg, conn = cfg_conn
    _sprzedaz(conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True)
    _sprzedaz(conn, numer="FV/2026/2", data="2026-08-05", stawka="23", netto="50000.00", vat="11500.00")
    _zakup(conn, numer="F/Z1", wplyw="2026-08-03", netto="4000.00", vat="920.00")
    _zakup(conn, numer="F/Z2", wplyw="2026-08-05", netto="2000.00", vat="460.00")

    wykluczone_wiersze = uslugi_zwolnienie_vat.naliczony_przed_utrata(cfg, conn, 2026)
    assert len(wykluczone_wiersze) == 1
    assert wykluczone_wiersze[0].dowod == "F/Z1"
    assert wykluczone_wiersze[0].data_wplywu == date(2026, 8, 3)
    assert wykluczone_wiersze[0].vat == Decimal("920.00")
    assert wykluczone_wiersze[0].dzien_utraty == date(2026, 8, 5)

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, okres=OKRES, rok=2026, dzisiaj=date(2026, 9, 1))
    pozycje = [p for p in skrzynka.pozycje if p.identyfikator == f"vat-naliczony-przed-utrata:{OKRES}"]
    assert len(pozycje) == 1
    assert pozycje[0].kategoria == "Do decyzji"
    assert "F/Z1" in pozycje[0].zdanie
    assert "Razem" in pozycje[0].zdanie


def test_zw_od_dnia_utraty_trafia_do_skrzynki_z_numerami(cfg_conn):
    """Art. 113 ust. 5: od czynności, która przekroczyła 240 000 zł, zwolnienia nie
    ma. Liczby ręcznie: 01.08 zw 200 000,00 zł (suma 200 000, zwolnione); 05.08 zw
    50 000,00 zł (suma 250 000 > 240 000: to D = 05.08.2026, a dokument wystawiono
    stawką „zw” — błąd, bo ta czynność podlega VAT); 07.08 zw 1 000,00 zł (po D,
    też bez VAT). Lista do korekty z VAT (art. 106j ust. 1 pkt 1): FV/2026/2 i
    FV/2026/3, nie FV/2026/1."""
    cfg, conn = cfg_conn
    _sprzedaz(conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True)
    _sprzedaz(conn, numer="FV/2026/2", data="2026-08-05", stawka="zw", netto="50000.00", vat="0.00", tryb_zwolniony=True)
    _sprzedaz(conn, numer="FV/2026/3", data="2026-08-07", stawka="zw", netto="1000.00", vat="0.00", tryb_zwolniony=True)

    wiersze = uslugi_zwolnienie_vat.zw_po_utracie(cfg, conn, 2026)
    assert [w.numer for w in wiersze] == ["FV/2026/2", "FV/2026/3"]
    assert [w.dzien for w in wiersze] == [date(2026, 8, 5), date(2026, 8, 7)]

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, okres=OKRES, rok=2026, dzisiaj=date(2026, 9, 1))
    pozycje = [p for p in skrzynka.pozycje if p.identyfikator == "vat-zw-po-utracie:2026"]
    assert len(pozycje) == 1
    assert pozycje[0].kategoria == "Do decyzji"
    assert "2 faktur" in pozycje[0].tytul
    assert "FV/2026/2 z dnia 2026-08-05" in pozycje[0].zdanie
    assert "FV/2026/3 z dnia 2026-08-07" in pozycje[0].zdanie
    assert "FV/2026/1" not in pozycje[0].zdanie
    assert "art. 106j ust. 1 pkt 1" in pozycje[0].naprawa
    # `faktury koryguj` zmienia tylko netto i zostawia zw, więc naprawa nie może wskazywać korekty z VAT jako polecenia.
    assert "`faktury koryguj` zmienia tylko netto" in pozycje[0].naprawa
    assert "poza programem" in pozycje[0].naprawa
    assert "Wystaw faktury" not in pozycje[0].naprawa


def test_bez_przekroczenia_nie_ma_zakupow_do_wylaczenia_ani_zw(cfg_conn):
    """Kontrola: sprzedaż poniżej limitu (200 000 zł zw, 2026) nie daje ani
    wyłączonego zakupu, ani faktury zw do korekty — funkcja nie wyłącza na
    zapas."""
    cfg, conn = cfg_conn
    _sprzedaz(conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True)
    _zakup(conn, numer="F/Z1", wplyw="2026-08-03", netto="4000.00", vat="920.00")

    assert uslugi_zwolnienie_vat.naliczony_przed_utrata(cfg, conn, 2026) == ()
    assert uslugi_zwolnienie_vat.zw_po_utracie(cfg, conn, 2026) == ()
    assert uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, OKRES) == jpk_dane.BRAK_KOREKT


def _scenariusz_utraty(conn: sqlite3.Connection) -> int:
    """Sprzedaż jak w pierwszym teście: D = 05.08.2026, P_38 = 11 500,00 zł.
    Zwraca id zakupu Z1 (wpływ 03.08, VAT 920,00): jedyny wyłączony w sierpniu."""
    _sprzedaz(conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True)
    _sprzedaz(conn, numer="FV/2026/2", data="2026-08-05", stawka="23", netto="50000.00", vat="11500.00")
    z1 = _zakup(conn, numer="F/Z1", wplyw="2026-08-03", netto="4000.00", vat="920.00")
    _zakup(conn, numer="F/Z2", wplyw="2026-08-05", netto="2000.00", vat="460.00")
    _zakup(conn, numer="F/Z3", wplyw="2026-08-10", netto="1000.00", vat="230.00")
    return z1


def test_ustalony_zakup_z_sierpnia_wchodzi_do_p48_miesiaca_utraty(cfg_conn):
    """Liczby ręcznie. Ten sam scenariusz co wyżej: Z1 (wpływ 03.08, VAT 920,00) wchodzi
    po decyzji właściciela (art. 91 ust. 7d: korekta w deklaracji za miesiąc zmiany, czyli
    sierpień). P_48 = 920 + 460 + 230 = 1 610,00. P_51 = 11 500 − 1 610 = 9 890,00 zł,
    to ta sama kwota, co bez jakiegokolwiek wyłączenia, bo decyzja przywraca odliczenie.
    Zakup zostaje w swoim okresie (sierpień), więc nic nie dopisuje się z innego miesiąca."""
    cfg, conn = cfg_conn
    z1 = _scenariusz_utraty(conn)
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst_testowy("zakup sprzed utraty"))

    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, OKRES)
    assert korekty.wykluczone == frozenset()
    assert korekty.dopisane == frozenset()

    dane_okresu = jpk_dane.zbierz(conn, OKRES, korekty=korekty)
    assert dane_okresu.p_48_podatek_naliczony == Decimal("1610")
    assert len(dane_okresu.zakup) == 3
    assert _pozycja_vat(cfg, conn, OKRES).kwota == Decimal("9890")

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, okres=OKRES, rok=2026, dzisiaj=date(2026, 9, 1))
    assert not [p for p in skrzynka.pozycje if p.identyfikator == f"vat-naliczony-przed-utrata:{OKRES}"]


def test_ustalony_zakup_z_wczesniejszego_okresu_przechodzi_do_p48_miesiaca_utraty(cfg_conn):
    """Liczby ręcznie. Zakup Z0 z 10.03.2026 (netto 500,00, VAT 115,00), wpływ w okresie
    zwolnienia, sprzed utraty. Bez decyzji wyłączony z marca i nieobecny w sierpniu.
    Po decyzji nadal nie wchodzi do P_48 marca (w marcu czynności były zwolnione), a wchodzi
    do P_48 sierpnia, miesiąca utraty (art. 91 ust. 7d). P_48 sierpnia = 460 + 230 + 115 = 805,00
    (Z1 bez decyzji nadal wyłączony). P_51 sierpnia = 11 500 − 805 = 10 695,00 zł."""
    cfg, conn = cfg_conn
    _scenariusz_utraty(conn)
    z0 = _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")

    assert uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, "2026-03").wykluczone == frozenset({z0})
    assert jpk_dane.zbierz(conn, "2026-03", korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, "2026-03")).p_48_podatek_naliczony == Decimal("0")

    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))

    marzec = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, "2026-03")
    assert marzec.wykluczone == frozenset({z0})
    assert jpk_dane.zbierz(conn, "2026-03", korekty=marzec).p_48_podatek_naliczony == Decimal("0")

    sierpien = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, OKRES)
    assert sierpien.dopisane == frozenset({z0})
    dane_okresu = jpk_dane.zbierz(conn, OKRES, korekty=sierpien)
    assert dane_okresu.p_48_podatek_naliczony == Decimal("805")
    assert _pozycja_vat(cfg, conn, OKRES).kwota == Decimal("10695")


def test_kwartal_jpk_v7k_liczy_wykluczenia_i_decyzje_tak_samo_jak_miesieczny(cfg_conn):
    """Liczby ręcznie. JPK_V7K za III kwartał (deklaracja za wrzesień, okres 2026-09).
    Sierpień ma zakupy Z1 (920), Z2 (460), Z3 (230). Bez decyzji wyłączony Z1: P_48 = 690.
    Bez jakichkolwiek korekt byłoby 1 610. Po decyzji o Z1: P_48 = 1 610. Ta sama funkcja
    `korekty_kwartalu` co dla miesięcznika, więc kwartał nie liczy osobno."""
    cfg, conn = cfg_conn
    z1 = _scenariusz_utraty(conn)

    kwartal = jpk_dane.zbierz_kwartal(
        conn, "2026-09", korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, "2026-09")
    )
    assert kwartal.kwartal_dane.p_48_podatek_naliczony == Decimal("690")
    assert len(kwartal.kwartal_dane.zakup) == 2

    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst_testowy("zakup kwartalny"))
    kwartal = jpk_dane.zbierz_kwartal(
        conn, "2026-09", korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, "2026-09")
    )
    assert kwartal.kwartal_dane.p_48_podatek_naliczony == Decimal("1610")
    assert len(kwartal.kwartal_dane.zakup) == 3


def test_cofniecie_decyzji_wraca_wylaczenie_i_zostawia_wpisy_w_dzienniku(cfg_conn):
    """Ustawienie i cofnięcie decyzji: P_48 wraca do 690,00, a dziennik niesie oba zdarzenia.
    Treść decyzji sprzed cofnięcia jest w `dane_przed`, bo po usunięciu wiersza nie ma jej
    nigdzie indziej."""
    cfg, conn = cfg_conn
    z1 = _scenariusz_utraty(conn)
    kontekst = kontekst_testowy("zakup sprzed utraty")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst)
    uslugi_zwolnienie_vat.cofnij_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst)

    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, OKRES)
    assert korekty.wykluczone == frozenset({z1})
    assert jpk_dane.zbierz(conn, OKRES, korekty=korekty).p_48_podatek_naliczony == Decimal("690")

    wpisy = dziennik.wpisy(conn, encja="zakup_zwiazany_ze_sprzedaza")
    assert [w["operacja"] for w in wpisy] == [
        "zakup_zwiazany_ze_sprzedaza_ustawiony",
        "zakup_zwiazany_ze_sprzedaza_cofniety",
    ]


def test_decyzja_odmawia_zakupu_po_dniu_utraty_i_drugiej_decyzji(cfg_conn):
    """Zakup Z2 z wpływem 05.08 (= D) jest po utracie: podlega VAT od początku, nie ma
    czego ustalać, więc program odmawia i nie zapisuje nic. Drugie ustawienie tego samego
    zakupu też jest odmową. Cofnięcie zakupu bez decyzji również."""
    cfg, conn = cfg_conn
    z1 = _scenariusz_utraty(conn)
    z2 = conn.execute("SELECT faktura_zakupu_id FROM rejestr_vat_zakup WHERE dowod_zakupu = 'F/Z2'").fetchone()[0]
    kontekst = kontekst_testowy("odmowy")

    with pytest.raises(NieprawidloweDaneError):
        uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z2, kontekst=kontekst)
    assert conn.execute("SELECT COUNT(*) FROM zakup_zwiazany_ze_sprzedaza").fetchone()[0] == 0

    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst)
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst)
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zwolnienie_vat.cofnij_zwiazek_zakupu(cfg, conn, z2, kontekst=kontekst)
    assert conn.execute("SELECT COUNT(*) FROM zakup_zwiazany_ze_sprzedaza").fetchone()[0] == 1


def test_zaleglosc_vat_za_sierpien_po_utracie_zwolnienia_liczy_zakup_przed_utrata_jako_wylaczony(cfg_conn):
    """Liczby ręcznie, te same co w `test_zakup_przed_utrata_nie_wchodzi_do_p48...`. Zaległość VAT (pozycja
    „VAT”, wpłata do zapłacenia) za sierpień 2026, bez wpłaty: P_51 = 11 500 − 690 = 10 810,00 zł, bo Z1
    (wpływ 03.08, VAT 920,00) jest wyłączony. Bez decyzji o Z1 zaległość to 10 810,00, a nie 9 890,00.

    Zaległości liczą VAT przez `zbierz` z korektami zakupu, a nie przez atrapę, więc tu to sprawdzamy na
    prawdziwym rejestrze. Profil: zwolnienie do 4.08, czynny od 5.08 (dzień utraty)."""
    from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
    from eliczydlo.zlozenia import model as zlozenia_model

    cfg, conn = cfg_conn
    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    wspolne = dict(
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    podatki_profil.zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 8, 4),
                          status_vat="zwolniony", **wspolne)
    podatki_profil.zapisz(conn, obowiazuje_od=date(2026, 8, 5), status_vat="czynny", **wspolne)

    _sprzedaz(conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True)
    _sprzedaz(conn, numer="FV/2026/2", data="2026-08-05", stawka="23", netto="50000.00", vat="11500.00")
    z1 = _zakup(conn, numer="F/Z1", wplyw="2026-08-03", netto="4000.00", vat="920.00")
    _zakup(conn, numer="F/Z2", wplyw="2026-08-05", netto="2000.00", vat="460.00")
    _zakup(conn, numer="F/Z3", wplyw="2026-08-10", netto="1000.00", vat="230.00")
    zlozenia_model.zapisz(conn, kanal="zus_dra", rodzaj="ZUS DRA", zlozono="2026-08-28 10:00",
                          status="przyjete", zrodlo="recznie", okres="2026-08")

    def zaleglosc_vat() -> Decimal:
        # Termin VAT za sierpień to 25.09; zakres zaległości sięga do wczoraj, więc dzisiaj musi być 26.09.
        wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 9, 26))
        return [z.brakuje for z in wynik.pozycje if z.obowiazek == "VAT" and z.okres == "2026-08"][0]

    assert zaleglosc_vat() == Decimal("10810")

    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst_testowy("decyzja"))
    assert zaleglosc_vat() == Decimal("9890")


def test_zaleglosc_vat_za_trzeci_kwartal_po_utracie_zwolnienia_liczy_zakup_przed_utrata_jako_wylaczony(cfg_conn):
    """Liczby ręcznie, te same faktury co w `test_zaleglosc_vat_za_sierpien_po_utracie_zwolnienia...`, ale przy
    metodzie kwartalnej (JPK_V7K, deklaracja za wrzesień, okres 2026-09). VAT należny sierpnia 11 500,00 zł.
    Zakupy: Z1 (wpływ 03.08) VAT 920,00 zł wyłączony bez decyzji, Z2 460,00 zł i Z3 230,00 zł wchodzą.
    P_48 kwartału = 690,00 zł, P_51 = 11 500 − 690 = 10 810,00 zł. Gdyby zaległość brała pusty zestaw korekt
    (`jpk_dane.BRAK_KOREKT`), P_48 wyniósłby 1 610,00 zł, a P_51 9 890,00 zł, więc test pada.
    Po decyzji o Z1 P_51 = 9 890,00 zł. Pozycja kwartalna to „VAT (kwartał)”, termin za III kwartał
    to 25.10.2026 (niedziela, więc 26.10); dzisiaj 27.10.2026 obejmuje ją w zakresie do wczoraj."""
    from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci

    cfg, conn = cfg_conn
    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    wspolne = dict(
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="kwartalna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    podatki_profil.zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 8, 4),
                          status_vat="zwolniony", **wspolne)
    podatki_profil.zapisz(conn, obowiazuje_od=date(2026, 8, 5), status_vat="czynny", **wspolne)
    z1 = _scenariusz_utraty(conn)

    def zaleglosc_vat_kwartalna() -> Decimal:
        wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 10, 27))
        return [z.brakuje for z in wynik.pozycje if z.obowiazek == "VAT (kwartał)" and z.okres == "2026-09"][0]

    assert zaleglosc_vat_kwartalna() == Decimal("10810")

    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst_testowy("decyzja kwartalna"))
    assert zaleglosc_vat_kwartalna() == Decimal("9890")
