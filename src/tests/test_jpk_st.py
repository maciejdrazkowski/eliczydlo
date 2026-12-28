"""Testy `jpk.st` — generator JPK_ST(1), ewidencja środków trwałych i
WNiP.

Walidacja idzie wobec PRAWDZIWEJ schemy `JPK_ST(1)_v1-2.xsd` pobranej z
gov.pl (patrz `src/eliczydlo/core/schematy_xsd/README.md`), nie wobec fixture'a — plik
składany do urzędu ma się zgadzać ze strukturą urzędu, a nie z naszym
wyobrażeniem o niej. Cały plik działa bez sieci: schema importuje
podschematy adresami `http://crd.gov.pl/...`, ale `core.xsd.WalidatorXSD`
rozwiązuje je lokalnie (`uri_mapper`, dowód w `test_core_xsd_offline.py`).

Dwie rzeczy są tu pilnowane osobno, bo obie są ciche, gdy się zepsują:

* **G_10 jest w PROCENTACH, a ewidencja trzyma ułamek** — 20%/rok leży w
  bazie jako `0.20`. Wpisanie tego wprost do pliku deklaruje stawkę
  0,20% i przechodzi walidację XSD bez mrugnięcia, bo obie liczby są
  poprawne względem typu `etd:TProcentowy`.
* **G_14 to odpisy ZA ROK, G_15 narastająco** — przy jednym roku
  działalności obie liczby są równe, więc test na jednym roku nie
  odróżnia poprawnej implementacji od pomylenia pól. Dlatego jeden z
  testów niżej rozciąga odpisy na dwa lata.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
import sqlite3
from datetime import date, datetime
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import st
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.podatki import amortyzacja_stawki
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import REPO_ROOT, kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7m import _KOD_URZEDU_TESTOWY, _zapisz_config

_XSD_SCIEZKA = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_ST(1)_v1-2.xsd"
_NS = {"jpk": st._NS_MAIN, "etd": st._NS_ETD}
_ZNACZNIK = datetime(2027, 4, 20, 8, 0, 0)


@pytest.fixture
def cfg(tmp_path):
    from eliczydlo.core import config as core_config

    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _przyjmij_laptop(conn: sqlite3.Connection, **nadpisania) -> int:
    """Środek trwały z kompletem danych JPK_ST — punkt wyjścia dla
    testów, które psują po jednej rzeczy naraz."""
    dane = {
        "nazwa": "Laptop roboczy",
        "kst": "487",
        "data_przyjecia": date(2026, 7, 20),
        "wartosc_poczatkowa": Decimal("6000.00"),
        "stawka_amortyzacji_roczna": Decimal("0.30"),
        "rodzaj_skladnika": "srodek_trwaly",
        "data_nabycia": date(2026, 7, 15),
        "sposob_nabycia": "F",
        "dokument_przyjecia": "OT/1/2026",
    }
    dane.update(nadpisania)
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        dane.pop("nazwa"),
        dane.pop("kst"),
        dane.pop("data_przyjecia"),
        dane.pop("wartosc_poczatkowa"),
        dane.pop("stawka_amortyzacji_roczna"),
        **dane,
    )


def _wpis_kpir(conn: sqlite3.Connection, miesiac: str, kwota: str) -> int:
    """Najuboższy wpis KPiR, jaki wystarczy odpisowi za wskazanie księgi.

    Dołożony przy migracji 0035: `odpis_amortyzacyjny` ma od niej
    `CHECK`, że wypełniona jest DOKŁADNIE JEDNA z kolumn `kpir_wpis_id`
    i `dekret_id` — odpis, który nie trafił do żadnej księgi, rozjeżdża
    ewidencję środków trwałych z księgą o swoją kwotę. Ten helper nadal
    omija `zaksieguj_odpis` (patrz `_dopisz_odpisy` niżej); dokłada
    wyłącznie wiersz, bez którego odpis nie miałby na co wskazać."""
    zero = "0"
    rok = int(miesiac[:4])
    lp = int(
        conn.execute(
            "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
        ).fetchone()[0]
    )
    cur = conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
            kol11_razem_przychod, kol12_zakup_towarow,
            kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
            kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
            zrodlo_typ
        ) VALUES (?, ?, ?, ?, 'Odpis amortyzacyjny', ?, ?, ?, ?, ?, ?, ?, ?, ?,
                  'odpis_amortyzacyjny')
        """,
        (
            rok,
            lp,
            miesiac,
            f"{miesiac}-01",
            zero,
            zero,
            zero,
            zero,
            zero,
            zero,
            kwota,
            kwota,
            zero,
        ),
    )
    return int(cur.lastrowid or 0)


def _dopisz_odpisy(conn: sqlite3.Connection, srodek_id: int, miesiace: dict[str, str]) -> None:
    """Wstawia odpisy wprost do `odpis_amortyzacyjny`, z pominięciem
    `zaksieguj_odpis`. Świadomie: ten test bada wyłącznie sumowanie
    odpisów do G_14/G_15, a `zaksieguj_odpis` ciągnie za sobą remanent,
    otwartość miesiąca i wpis do KPiR — czyli warunki, które tu nic nie
    weryfikują, a potrafią zepsuć test z powodu niezwiązanego ze
    strukturą JPK_ST."""
    for miesiac, kwota in miesiace.items():
        conn.execute(
            "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, kpir_wpis_id) "
            "VALUES (?, ?, ?, ?)",
            (srodek_id, miesiac, kwota, _wpis_kpir(conn, miesiac, kwota)),
        )
    conn.commit()


def _dopisz_plan_do_grudnia(conn: sqlite3.Connection, srodek_id: int, rok: int) -> None:
    """Zaksięgowany odpis za każdą ratę planu do 31 grudnia `rok`, której jeszcze nie ma w księdze.
    Kwota z planu: ten helper ma tylko przejść kontrolę kompletności, a G_14/G_15 w tych testach nie są
    asercjami."""
    brakujace = {
        rata.miesiac: str(rata.kwota)
        for rata in srodki_trwale.plan_odpisow(conn, srodek_id)
        if rata.miesiac <= f"{rok}-12" and not rata.zaksiegowany
    }
    _dopisz_odpisy(conn, srodek_id, brakujace)


def _xml(conn: sqlite3.Connection, rok: int = 2026) -> etree._Element:
    dane = st.zbierz(conn, rok)
    surowe = st.buduj_xml(
        dane,
        nip="1122003017",
        imie="Jan",
        nazwisko="Kowalski",
        data_urodzenia=date(1990, 1, 1),
        email="test@example.com",
        kod_urzedu=_KOD_URZEDU_TESTOWY,
        data_wytworzenia=_ZNACZNIK,
    )
    return etree.fromstring(surowe)


def _tekst(korzen: etree._Element, sciezka: str) -> str | None:
    znalezione = korzen.findall(sciezka, namespaces=_NS)
    if not znalezione:
        return None
    return znalezione[0].text


# --- walidacja wobec urzędowej schemy ---


def test_wygenerowany_plik_przechodzi_walidacje_realna_schema(conn, cfg):
    srodek_id = _przyjmij_laptop(conn)
    _dopisz_odpisy(conn, srodek_id, {"2026-07": "150.00", "2026-08": "150.00"})
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    # `generuj` waliduje samo z siebie (nie wypuszcza XML-a, który nie
    # przechodzi) — powtórzenie wprost, żeby test padał na walidacji, a
    # nie dopiero na zapisie pliku.
    WalidatorXSD(_XSD_SCIEZKA).waliduj_lub_wyjatek(wynik.xml_bytes)
    assert not wynik.sciezka_xml.exists(), "generator niczego nie zapisuje; plik zapisuje usługa"
    assert wynik.sciezka_xml.name == "JPK_ST_2026.xml"


def test_pusta_ewidencja_daje_poprawny_plik_bez_wierszy(conn, cfg):
    """Rok bez ani jednego środka trwałego to nie jest błąd — schema
    dopuszcza `PKPIR` bez wierszy (`minOccurs="0"`). Program ma wtedy
    złożyć pusty plik, a nie odmówić."""
    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    WalidatorXSD(_XSD_SCIEZKA).waliduj_lub_wyjatek(wynik.xml_bytes)
    assert wynik.dane.wiersze == ()


def test_dwa_wywolania_daja_te_same_bajty(conn, cfg):
    srodek_id = _przyjmij_laptop(conn)
    _dopisz_odpisy(conn, srodek_id, {"2026-07": "150.00"})
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)

    pierwszy = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)
    drugi = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert pierwszy.xml_bytes == drugi.xml_bytes


# --- pola, które łatwo pomylić po cichu ---


def test_stawka_amortyzacji_idzie_w_procentach_nie_w_ulamku(conn):
    _przyjmij_laptop(conn, stawka_amortyzacji_roczna=Decimal("0.20"))

    korzen = _xml(conn)

    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_10") == "20.00"


def test_odpisy_za_rok_i_narastajaco_to_dwie_rozne_liczby(conn):
    """G_14 (suma odpisów ZA DANY ROK) i G_15 (narastająco w całym
    okresie amortyzacji) są równe przy jednym roku amortyzacji — dopiero
    drugi rok odróżnia poprawne wypełnienie od pomylenia pól."""
    srodek_id = _przyjmij_laptop(conn, data_przyjecia=date(2026, 11, 1))
    _dopisz_odpisy(
        conn,
        srodek_id,
        {"2026-11": "150.00", "2026-12": "150.00", "2027-01": "150.00"},
    )

    korzen_2027 = _xml(conn, rok=2027)

    assert _tekst(korzen_2027, "jpk:PKPIR/jpk:Wiersz/jpk:G_14") == "150.00"
    assert _tekst(korzen_2027, "jpk:PKPIR/jpk:Wiersz/jpk:G_15") == "450.00"


def test_srodek_trwaly_dostaje_G_2_a_wnip_G_3(conn):
    """`xsd:choice` — dokładnie jedno z dwóch pól. Wybór zależy od
    `rodzaj_skladnika`, bo program nie ma jak zgadnąć, czy licencja to
    środek trwały."""
    _przyjmij_laptop(conn, rodzaj_skladnika="srodek_trwaly", data_nabycia=date(2026, 7, 15))
    _przyjmij_laptop(
        conn,
        nazwa="Licencja na oprogramowanie",
        kst="",
        rodzaj_skladnika="wnip",
        rodzaj_wnip="licencja_program",
        data_przyjecia=date(2026, 8, 1),
        data_nabycia=date(2026, 7, 30),
        sposob_nabycia="S",
    )

    korzen = _xml(conn)
    wiersze = korzen.findall("jpk:PKPIR/jpk:Wiersz", namespaces=_NS)

    assert len(wiersze) == 2
    assert wiersze[0].find("jpk:G_2", namespaces=_NS).text == "2026-07-15"
    assert wiersze[0].find("jpk:G_3", namespaces=_NS) is None
    assert wiersze[1].find("jpk:G_3", namespaces=_NS).text == "2026-07-30"
    assert wiersze[1].find("jpk:G_2", namespaces=_NS) is None


def test_data_nabycia_i_data_przyjecia_to_dwa_rozne_pola(conn):
    """Sprzęt kupiony w grudniu i wprowadzony do ewidencji w styczniu ma
    dwie różne daty — dokładnie po to migracja 0022 dołożyła kolumnę."""
    _przyjmij_laptop(conn, data_nabycia=date(2025, 12, 20), data_przyjecia=date(2026, 1, 8))

    korzen = _xml(conn)

    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_2") == "2025-12-20"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_4") == "2026-01-08"


def test_naglowek_i_znacznik_ewidencji(conn):
    _przyjmij_laptop(conn)

    korzen = _xml(conn)
    kod = korzen.find("jpk:Naglowek/jpk:KodFormularza", namespaces=_NS)

    assert kod.text == "JPK_ST"
    assert kod.get("kodSystemowy") == "JPK_ST (1)"
    assert kod.get("wersjaSchemy") == "1-2"
    assert _tekst(korzen, "jpk:Naglowek/jpk:DataOd") == "2026-01-01"
    assert _tekst(korzen, "jpk:Naglowek/jpk:DataDo") == "2026-12-31"
    # ZnacznikST = 2 (ewidencja dla PKPiR), nie 1 (wykaz dla ryczałtu).
    assert _tekst(korzen, "jpk:Podmiot1/jpk:ZnacznikST") == "2"


# --- zakres roku ---


def test_srodek_przyjety_po_koncu_roku_nie_wchodzi_do_pliku(conn):
    """Ewidencja za 2026 r. opisuje stan na 31.12.2026. Środek przyjęty
    w styczniu 2027 r. nie był wtedy w ewidencji."""
    _przyjmij_laptop(conn, data_przyjecia=date(2027, 1, 15), data_nabycia=date(2027, 1, 10))

    dane = st.zbierz(conn, 2026)

    assert dane.wiersze == ()


def test_srodek_z_lat_wczesniejszych_zostaje_w_ewidencji(conn):
    """Ewidencja jest narastająca — środek przyjęty w 2026 r. jest w
    pliku za 2027 r. tak samo jak w pliku za 2026 r."""
    srodek_id = _przyjmij_laptop(conn)
    _dopisz_odpisy(conn, srodek_id, {"2026-08": "150.00"})

    dane = st.zbierz(conn, 2027)

    assert len(dane.wiersze) == 1
    assert dane.wiersze[0].odpisy_za_rok == Decimal("0")
    assert dane.wiersze[0].odpisy_narastajaco == Decimal("150.00")


# --- odmowa zamiast zgadywania ---


def test_srodek_bez_danych_jpk_st_blokuje_generowanie(conn, cfg):
    """Środek przyjęty przed migracją 0022 nie ma daty nabycia ani
    sposobu nabycia. Program odmawia i mówi, którego środka to dotyczy —
    nie wpisuje w deklarację daty przyjęcia w miejsce daty nabycia."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Stary sprzęt",
        "487",
        date(2026, 7, 20),
        Decimal("6000.00"),
        Decimal("0.30"),
    )

    with pytest.raises(VatJpkError) as e:
        st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    komunikat = str(e.value)
    assert f"id={srodek_id}" in komunikat
    assert "Stary sprzęt" in komunikat
    assert "data nabycia" in komunikat
    assert "sposób nabycia" in komunikat
    assert "rodzaj składnika" in komunikat
    assert "uzupelnij" in komunikat


def test_uzupelnienie_danych_odblokowuje_generowanie(conn, cfg):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Stary sprzęt", "487", date(2026, 7, 20), Decimal("6000.00"), Decimal("0.30")
    )

    srodki_trwale.uzupelnij_dane_jpk_st(
        conn,
        srodek_id,
        rodzaj_skladnika="srodek_trwaly",
        data_nabycia=date(2026, 7, 15),
        sposob_nabycia="F",
    )
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)
    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    WalidatorXSD(_XSD_SCIEZKA).waliduj_lub_wyjatek(wynik.xml_bytes)
    assert _tekst(etree.fromstring(wynik.xml_bytes), "jpk:PKPIR/jpk:Wiersz/jpk:G_6") == "F"


def test_uzupelnienie_zostawia_slad_w_dzienniku(conn):
    """Wpisanie po latach daty nabycia do deklaracji musi być widoczne —
    dziennik zapisuje stan przed i po."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Stary sprzęt", "487", date(2026, 7, 20), Decimal("6000.00"), Decimal("0.30")
    )

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, sposob_nabycia="D")

    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'uzupelnienie_danych_jpk_st'"
    ).fetchone()
    assert wpis is not None
    assert '"sposob_nabycia": null' in wpis[0]
    assert '"sposob_nabycia": "D"' in wpis[1]


def test_spolka_nie_podaje_kategorii_samochodu(conn, cfg, monkeypatch):
    # Spółka z o.o. liczy limit odpisu z napędu i emisji CO2, więc kategorii do jej składnika nie dopisuje się.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód", "741", date(2026, 7, 20), Decimal("6000.00"), Decimal("0.20")
    )
    monkeypatch.setattr(ksiegi_dokumenty, "prowadzi_ksiegi_handlowe", lambda _cfg: True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.uzupelnij_dane_jpk_st_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            srodek_trwaly_id=srodek_id,
            rok_eksportu=2026,
            kategoria_samochodu="a",
        )
    assert blad.value.kod == "kpir.kategoria_nie_dla_spolki"
    wiersz = conn.execute("SELECT kategoria_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    assert wiersz[0] is None


def test_uzupelnienie_nie_kasuje_pol_ktorych_nie_podano(conn):
    """`None` znaczy „nie ruszaj", nie „wyczyść" — inaczej uzupełnienie
    jednego pola gubiłoby pozostałe."""
    srodek_id = _przyjmij_laptop(conn)

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, sposob_nabycia="S")

    wiersz = conn.execute(
        "SELECT rodzaj_skladnika, data_nabycia, sposob_nabycia, dokument_przyjecia "
        "FROM srodek_trwaly WHERE id = ?",
        (srodek_id,),
    ).fetchone()
    assert tuple(wiersz) == ("srodek_trwaly", "2026-07-15", "S", "OT/1/2026")


@pytest.mark.parametrize(
    "pole,wartosc",
    [("rodzaj_skladnika", "srodek-trwaly"), ("sposob_nabycia", "X")],
)
def test_kod_spoza_slownika_schemy_odrzucany_przy_wpisie(conn, pole: str, wartosc: str):
    """Literówka w kodzie ma paść przy przyjęciu środka, a nie rok
    później przy walidacji XSD. `X` jest kodem prawdziwym — ale w
    słowniku `TWykreslenie`, nie `TNabycia`; pomylenie tych dwóch jest
    dokładnie tym błędem, który ta kontrola ma łapać."""
    with pytest.raises(ValueError):
        _przyjmij_laptop(conn, **{pole: wartosc})


def test_metoda_spoza_przyjmowanych_konczy_sie_odmowa(conn):
    """`CHECK` w migracji 0124 dopuszcza liniową, degresywną i jednorazową,
    ale gdyby baza przyszła skąd indziej, generator nie zgaduje kodu ze
    słownika `TMetodaAmortyzacji`. Wartość `bezprzepisowa` nie ma kodu w
    schemie ani w słowniku programu."""
    srodek_id = _przyjmij_laptop(conn)
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute(
        "UPDATE srodek_trwaly SET metoda_amortyzacji = 'bezprzepisowa' WHERE id = ?",
        (srodek_id,),
    )
    conn.commit()

    with pytest.raises(VatJpkError, match="TMetodaAmortyzacji"):
        st.zbierz(conn, 2026)


def test_degresywna_idzie_do_G_9_jako_D(conn, cfg):
    """Degresywna przyjęta przez program (CHECK 0124) ma trafić do pliku jako `D`,
    a nie rozbić generowanie. Dane ręczne: 6000 zł, stawka 30 % rocznie,
    G_10 = 30.00, G_12 = 6000.00. Przed poprawką `zbierz` odmawia
    (`jpk.brak_danych_srodka_trwalego`)."""
    srodek_id = _przyjmij_laptop(conn, metoda="degresywna")
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    WalidatorXSD(_XSD_SCIEZKA).waliduj_lub_wyjatek(wynik.xml_bytes)
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_7") == "Laptop roboczy"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_8") == "487"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_9") == "D"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_10") == "30.00"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_12") == "6000.00"


def test_jednorazowa_idzie_do_G_9_jako_J_ze_stawka_100(conn, cfg):
    """Odpis jednorazowy to stawka 100 % (`_przyjmij_laptop` z `stawka=None`, bo
    program dla `jednorazowa` nie przyjmuje innej). Dane ręczne: 12000 zł,
    G_9 = `J`, G_10 = 100.00, G_12 = 12000.00. Limit z art. 22k ust. 7 przy
    jednym środku 12000 zł (kurs 4,25 zl/EUR, limit 50 000 EUR = 212 500 zł)
    nie jest przekroczony."""
    srodek_id = _przyjmij_laptop(
        conn,
        metoda="jednorazowa",
        stawka_amortyzacji_roczna=None,
        wartosc_poczatkowa=Decimal("12000.00"),
        uprawnienie_jednorazowe=True,
        kurs_euro=Decimal("4.2500"),
    )
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    WalidatorXSD(_XSD_SCIEZKA).waliduj_lub_wyjatek(wynik.xml_bytes)
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_9") == "J"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_10") == "100.00"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_12") == "12000.00"


# --- G_18/G_19/G_20 (wykreślenie z ewidencji, dodane wraz ze zbyciem) ---


def _laptop_zbyty(conn: sqlite3.Connection) -> int:
    """Laptop przyjęty 20.07.2026, jedna rata (VIII) zaksięgowana, zbyty
    20.09.2026 sprzedażą. `zaksieguj_odpis`/`zbadz_skladnik` wymagają
    remanentu roku i otwartego miesiąca — stąd remanent w tej funkcji, a
    nie w fixture `conn`, żeby pozostałe testy w tym pliku (które nie
    znają zbycia) go nie potrzebowały."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    srodek_id = _przyjmij_laptop(conn)
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Umowa sprzedaży z 20.09.2026",
        przychod=Decimal("8000"),
    )
    return srodek_id


def test_zbyty_skladnik_wypelnia_G18_G19_G20_i_przechodzi_walidacje(conn, cfg):
    _laptop_zbyty(conn)

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    WalidatorXSD(_XSD_SCIEZKA).waliduj_lub_wyjatek(wynik.xml_bytes)
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_18") == "2026-09-20"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_19") == "S"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_20") == "Umowa sprzedaży z 20.09.2026"
    # G_21 (numer KSeF zbycia) świadomie nieobsługiwany — `srodek_trwaly`
    # nie trzyma numeru KSeF, więc element `KSeF` nie może się pojawić.
    assert korzen.find("jpk:PKPIR/jpk:Wiersz/jpk:KSeF", namespaces=_NS) is None


def test_zbycie_po_31_grudnia_nie_wchodzi_do_pliku_za_poprzedni_rok(conn, cfg):
    """Laptop zbyty 15.02.2027 r. Plik za 2026 r. opisuje stan na 31.12.2026,
    więc nie ma w nim wykreślenia (brak G_18/G_19/G_20). Plik za 2027 r. ma
    G_18 = 2027-02-15. Dane ręczne: data zbycia 15.02.2027 > 31.12.2026."""
    srodek_id = _przyjmij_laptop(conn)
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = ?, przyczyna_zbycia = ?, "
        "dokument_zbycia = ? WHERE id = ?",
        ("2027-02-15", "S", "Umowa sprzedazy z 15.02.2027", srodek_id),
    )
    conn.commit()
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)

    za_2026 = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    WalidatorXSD(_XSD_SCIEZKA).waliduj_lub_wyjatek(za_2026.xml_bytes)
    korzen_2026 = etree.fromstring(za_2026.xml_bytes)
    assert korzen_2026.find("jpk:PKPIR/jpk:Wiersz/jpk:G_18", namespaces=_NS) is None
    assert korzen_2026.find("jpk:PKPIR/jpk:Wiersz/jpk:G_19", namespaces=_NS) is None
    assert korzen_2026.find("jpk:PKPIR/jpk:Wiersz/jpk:G_20", namespaces=_NS) is None

    _dopisz_plan_do_grudnia(conn, srodek_id, 2027)
    za_2027 = st.generuj(conn, cfg, 2027, data_wytworzenia=_ZNACZNIK)
    korzen_2027 = etree.fromstring(za_2027.xml_bytes)
    assert _tekst(korzen_2027, "jpk:PKPIR/jpk:Wiersz/jpk:G_18") == "2027-02-15"


def test_niekompletne_zbycie_po_koncu_roku_nie_blokuje_pliku_tego_roku(conn, cfg):
    """`data_zbycia` w 2027 bez przyczyny i dokumentu nie dotyczy pliku za 2026 r.:
    ten plik nie zawiera wykreślenia, więc odmowa z powodu brakujących G_19/G_20
    byłaby błędna. Plik za 2027 r. dalej odmówi (`test_zbycie_niekompletne...`)."""
    srodek_id = _przyjmij_laptop(conn)
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = ? WHERE id = ?",
        ("2027-02-15", srodek_id),
    )
    conn.commit()
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    korzen = etree.fromstring(wynik.xml_bytes)
    assert korzen.find("jpk:PKPIR/jpk:Wiersz/jpk:G_18", namespaces=_NS) is None


def test_G_10_za_rok_zmiany_stawki_pokazuje_stawke_tego_roku(conn, cfg):
    """Zmiana stawki na 2027 (art. 22i ust. 9 PIT): G_10 zostaje stawką BAZOWĄ
    środka (30,00 przy stawce 0,30), a stawka roku zmiany (0,20 -> 20,00) idzie
    do G_11 tylko w pliku za 2027. Plik za 2026 nie ma G_11 wcale."""
    srodek_id = _przyjmij_laptop(conn)
    amortyzacja_stawki.zapisz_zmiane(
        conn, srodek_trwaly_id=srodek_id, rok=2027, stawka=Decimal("0.20"), podstawa=None
    )
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)
    _dopisz_plan_do_grudnia(conn, srodek_id, 2027)

    za_2027 = etree.fromstring(st.generuj(conn, cfg, 2027, data_wytworzenia=_ZNACZNIK).xml_bytes)
    za_2026 = etree.fromstring(st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK).xml_bytes)
    assert _tekst(za_2027, "jpk:PKPIR/jpk:Wiersz/jpk:G_10") == "30.00"
    assert _tekst(za_2027, "jpk:PKPIR/jpk:Wiersz/jpk:G_11") == "20.00"
    assert _tekst(za_2026, "jpk:PKPIR/jpk:Wiersz/jpk:G_10") == "30.00"
    assert za_2026.find("jpk:PKPIR/jpk:Wiersz/jpk:G_11", namespaces=_NS) is None


def test_niezbyty_skladnik_nie_ma_G18_G19_G20_ani_pustych_elementow(conn):
    """Sekwencja G_18/G_19/G_20 jest w schemie opcjonalna — składnik bez
    zbycia ma jej NIE MIEĆ w ogóle, a nie mieć puste elementy."""
    _przyjmij_laptop(conn)

    korzen = _xml(conn)

    assert korzen.find("jpk:PKPIR/jpk:Wiersz/jpk:G_18", namespaces=_NS) is None
    assert korzen.find("jpk:PKPIR/jpk:Wiersz/jpk:G_19", namespaces=_NS) is None
    assert korzen.find("jpk:PKPIR/jpk:Wiersz/jpk:G_20", namespaces=_NS) is None
    # Bajt w bajt: żaden z tagów G_18/G_19/G_20 nie ma prawa wystąpić w
    # surowym XML-u składnika bez zbycia (nawet jako pusty element).
    surowe = etree.tostring(korzen, encoding="unicode")
    assert "G_18" not in surowe
    assert "G_19" not in surowe
    assert "G_20" not in surowe


def test_zbycie_niekompletne_w_bazie_blokuje_generowanie(conn, cfg):
    """`data_zbycia` bez `przyczyna_zbycia`/`dokument_zbycia` nie powinno
    się zdarzyć przez `zbadz_skladnik` (zapisuje je zawsze razem), ale
    generator ma się bronić, gdyby dane trafiły tam inną drogą — tak jak
    przy metodzie amortyzacji."""
    srodek_id = _przyjmij_laptop(conn)
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = ? WHERE id = ?",
        ("2026-09-20", srodek_id),
    )
    conn.commit()

    with pytest.raises(VatJpkError) as e:
        st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    komunikat = str(e.value)
    assert f"id={srodek_id}" in komunikat
    assert "przyczyna zbycia" in komunikat
    assert "numer dokumentu wykreślenia" in komunikat


def test_kod_przyczyny_zbycia_spoza_slownika_blokuje_generowanie(conn, cfg):
    """`przyczyna_zbycia` ma CHECK w migracji 0024 dopuszczający tylko
    kody `TWykreslenie` — gdyby ktoś go obszedł, generator nie ma
    wpuścić nieznanego kodu do deklaracji."""
    srodek_id = _przyjmij_laptop(conn)
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = ?, przyczyna_zbycia = ?, "
        "dokument_zbycia = ? WHERE id = ?",
        ("2026-09-20", "Z", "Umowa", srodek_id),
    )
    conn.commit()

    with pytest.raises(VatJpkError, match="TWykreslenie"):
        st.zbierz(conn, 2026)


# --- forma opodatkowania: ZnacznikST=2 tylko dla PKPiR ---


def _profil_z_forma(conn: sqlite3.Connection, forma: str) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        forma_opodatkowania=forma,
        kod_urzedu_skarbowego=_KOD_URZEDU_TESTOWY,
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_ryczaltowiec_dostaje_odmowe_zamiast_znacznika_pkpir(conn, cfg):
    """Forma ryczałt na 31.12.2026: program nie wytwarza wariantu EWP (ZnacznikST=1),
    więc odmawia z kodem `jpk.st_forma_ryczalt`. Przed poprawką ta generacja
    przechodziła i wypisywała ZnacznikST=2 (ewidencja PKPiR) podatnikowi na ryczałcie."""
    _przyjmij_laptop(conn)
    _profil_z_forma(conn, "ryczalt")

    with pytest.raises(VatJpkError) as e:
        st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert e.value.kod == "jpk.st_forma_ryczalt"
    assert "ryczałt" in str(e.value)


def test_niezaksiegowane_raty_do_grudnia_odmawiaja_generowania(conn, cfg):
    """Laptop 6000,00 zł, stawka 30 % liniowo, przyjęty 20.07.2026. Rata 6000 x 0,30 / 12 = 150,00 zł,
    pierwsza za sierpień 2026. Do grudnia to pięć rat: 5 x 150,00 = 750,00 zł. Bez zaksięgowanych
    odpisów G_14 byłoby 0,00, więc plik nie może powstać. Przed poprawką generowanie przechodziło."""
    srodek_id = _przyjmij_laptop(conn)
    # Remanent 2026 sprawia, że raty są do zaksięgowania (rok prowadzony w KPiR); bez niego kontrola
    # zamieniłaby te raty w ostrzeżenie, a nie w odmowę.
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))

    with pytest.raises(VatJpkError) as e:
        st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    komunikat = str(e.value)
    assert f"id={srodek_id}" in komunikat
    assert "5 odpisów z planu" in komunikat
    assert "2026-08" in komunikat and "2026-12" in komunikat
    assert "150.00 zł" in komunikat

    _dopisz_odpisy(
        conn, srodek_id, {f"2026-{m:02d}": "150.00" for m in range(8, 13)}
    )
    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_14") == "750.00"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_15") == "750.00"


def test_luka_w_zamknietym_miesiacu_daje_plik_z_ostrzezeniem(conn, cfg):
    """Remanent 2026 jest, więc rata za sierpień dałaby się zaksięgować, ale sierpień jest zamknięty: odpisu już
    nie wpiszemy. Plik powstaje bez niego, z ostrzeżeniem z miesiącem. Raty wrzesień–grudzień są zaksięgowane:
    4 x 150,00 zł = 600,00 zł (sumy G_14 i G_15 liczą tylko zaksięgowane odpisy, G_15 dodatkowo odpisy sprzed programu)."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek_id = _przyjmij_laptop(conn)
    _dopisz_odpisy(conn, srodek_id, {f"2026-{m:02d}": "150.00" for m in range(9, 13)})
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-08')")
    conn.commit()

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert len(wynik.ostrzezenia) == 1
    assert "2026-08" in wynik.ostrzezenia[0]
    # Liczba to pary środek i miesiąc: tu jeden odpis, a G_14 i G_15 liczą (poprawnie) tylko zaksięgowane odpisy.
    assert wynik.ostrzezenia[0].startswith("Odpisów: 1, nie da się już zaksięgować")
    assert "liczą tylko zaksięgowane odpisy" in wynik.ostrzezenia[0]
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_14") == "600.00"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_15") == "600.00"


def test_srodek_sprzed_programu_bez_remanentu_daje_plik_z_ostrzezeniem(conn, cfg):
    """Środek przyjęty 10.03.2025, przed prowadzeniem KPiR w programie: nie ma remanentu za 2025, więc jego raty
    nie wrócą do księgi. Odmowa zablokowałaby plik na zawsze (plan jest narastający), więc plik powstaje
    z ostrzeżeniem z listą miesięcy, a środek jest w ewidencji."""
    _przyjmij_laptop(conn, data_przyjecia=date(2025, 3, 10), data_nabycia=date(2025, 3, 5))

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert len(wynik.dane.wiersze) == 1
    assert any("2025-04" in ostrzezenie for ostrzezenie in wynik.ostrzezenia)


def test_podatnik_na_pkpir_dostaje_plik_z_znacznikiem_2(conn, cfg):
    """Strażnik: forma liniowa na 31.12 nie odmawia i plik ma ZnacznikST=2."""
    srodek_id = _przyjmij_laptop(conn)
    _profil_z_forma(conn, "liniowy")
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    WalidatorXSD(_XSD_SCIEZKA).waliduj_lub_wyjatek(wynik.xml_bytes)
    assert _tekst(etree.fromstring(wynik.xml_bytes), "jpk:Podmiot1/jpk:ZnacznikST") == "2"


def test_miesiace_po_zakonczeniu_dzialalnosci_nie_daja_odmowy_ani_ostrzezenia(conn, cfg):
    """Laptop 6000,00 zł, stawka 30 % liniowo, przyjęty 20.07.2026: rata 150,00 zł od sierpnia. Działalność kończy się
    30.09.2026, więc do KPiR wchodzą odpisy za sierpień i wrzesień: 2 x 150,00 zł = 300,00 zł. Raty za październik–grudzień
    leżą po końcu KPiR i nie da się ich zaksięgować, więc plik powstaje bez odmowy i bez ostrzeżenia. Przed poprawką
    kontrola żądała tych odpisów jako brakujących, a ich zaksięgowanie odmawiałoby z powodu daty zakończenia."""
    srodek_id = _przyjmij_laptop(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2026, 9, 30)
    _dopisz_odpisy(conn, srodek_id, {"2026-08": "150.00", "2026-09": "150.00"})

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert wynik.ostrzezenia == ()
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_14") == "300.00"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_15") == "300.00"


def test_odpisy_przed_programem_wchodza_do_G15_bez_ostrzezen(conn, cfg):
    """Środek 12 000 zł, stawka 20 %, przyjęty 10.03.2025, przed programem odpisy 1 800 zł do 2025-12 (9 rat po 200 zł).
    W 2026 zaksięgowano raty 01–03 po 200 zł i zbyto go 15.03.2026. Ręcznie: G_14 = 3 x 200 = 600,00 zł;
    G_15 = 1 800 + 600 = 2 400,00 zł (narastająco, odpisy przed programem wchodzą do G_15, nie do G_14).
    Raty 2025-04..12 są w odpisach przed programem, więc plan ich nie ma i nie ma ostrzeżeń."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek_id = _przyjmij_laptop(
        conn,
        kst="491",
        data_przyjecia=date(2025, 3, 10),
        data_nabycia=date(2025, 3, 5),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        odpisy_przed_programem=Decimal("1800"),
        odpisy_przed_programem_do="2025-12",
    )
    _dopisz_odpisy(conn, srodek_id, {"2026-01": "200.00", "2026-02": "200.00", "2026-03": "200.00"})
    srodki_trwale.zbadz_skladnik(
        conn, srodek_id, data_zbycia=date(2026, 3, 15),
        przyczyna=srodki_trwale.PRZYCZYNA_ODPLATNE_ZBYCIE, dokument="FV/3/2026", przychod=Decimal("5000"),
    )

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert wynik.ostrzezenia == ()
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_14") == "600.00"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_15") == "2400.00"


def test_plan_po_odpisach_przed_programem_bez_zaleglosci_w_G14_i_G15(conn, cfg):
    """Środek 12 000 zł, stawka 30 %, przyjęty 10.02.2025 (pierwsza rata za 2025-03), przed programem odpisy 3 000 zł
    do 2025-12 (10 rat po 300 zł). W 2026 zaksięgowano 12 rat po 300 zł. Ręcznie: G_14 = 12 x 300 = 3 600,00 zł;
    G_15 = 3 000 + 3 600 = 6 600,00 zł. Plan po 2025-12 sumuje się do 9 000 zł (12 000 - 3 000), czyli 2026 r. i 18 rat
    po nim, a rat 2026 nie trzeba dopisywać, bo są zaksięgowane."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek_id = _przyjmij_laptop(
        conn,
        data_przyjecia=date(2025, 2, 10),
        data_nabycia=date(2025, 2, 5),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.30"),
        odpisy_przed_programem=Decimal("3000"),
        odpisy_przed_programem_do="2025-12",
    )
    _dopisz_odpisy(conn, srodek_id, {f"2026-{m:02d}": "300.00" for m in range(1, 13)})

    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    assert sum((p.kwota for p in plan if p.miesiac > "2025-12"), Decimal("0")) == Decimal("9000")

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert wynik.ostrzezenia == ()
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_14") == "3600.00"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_15") == "6600.00"


def test_jpk_st_nie_zada_raty_zbytego_skladnika_z_luki_po_otwarciu_miesiaca(conn, cfg):
    """Ręcznie: 12 000 zł, stawka 20 %, rata 200 zł, przyjęty 15.07.2026, pierwsza rata 2026-08. Odpisy 2026-08
    i 2026-10 zaksięgowane (400 zł), 2026-09 zamknięty bez raty (luka 200 zł). Zbycie 20.10.2026, więc rata 2026-09 leży
    w miesiącach do zbycia włącznie i po otwarciu miesiąca nie wraca do księgi (`odpis_po_zbyciu_w_koszcie`).
    JPK_ST za 2026 nie może jej żądać: `srodek-trwaly odpis` by odmówił, a plik zostałby zablokowany na zawsze.
    Oczekiwane: plik powstaje z ostrzeżeniem o tej racie (bez możliwości), G_14 = 400,00 zł i G_15 = 400,00 zł."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek_id = _przyjmij_laptop(
        conn,
        nazwa="Laptop zbyty",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000.00"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-09')")
    conn.commit()
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-10")
    srodki_trwale.zbadz_skladnik(
        conn, srodek_id, data_zbycia=date(2026, 10, 20),
        przyczyna=srodki_trwale.PRZYCZYNA_ODPLATNE_ZBYCIE, dokument="FV/10/2026", przychod=Decimal("5000"),
    )
    kpir_zamkniecie.otworz_miesiac(conn, "2026-09", "spóźniona faktura")

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert any("2026-09" in ostrzezenie for ostrzezenie in wynik.ostrzezenia)
    korzen = etree.fromstring(wynik.xml_bytes)
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_14") == "400.00"
    assert _tekst(korzen, "jpk:PKPIR/jpk:Wiersz/jpk:G_15") == "400.00"


def test_luka_przy_zbyciu_bez_kosztu_daje_odpis_do_zaksiegowania(conn, cfg):
    """Zbycie bez kosztu (cele osobiste) nie zapisuje wartości
    niezamortyzowanej w KPiR, więc rata do miesiąca zbycia wolno zaksięgować po otwarciu miesiąca. Ręcznie: laptop
    8 000 zł, stawka 30 % (najwyższa z Wykazu dla KŚT 487), rata 8 000 × 0,30 / 12 = 200 zł. Wrzesień 2026 zamknięty
    bez odpisu, zbycie 20.10.2026 na cele osobiste (koszt 0, bez wpisu zbycia w KPiR). Po otwarciu września odpis
    200,00 zł przechodzi, a
    `odpis_po_zbyciu_w_koszcie` jest fałszem, bo zbycie nie zaksięgowało kosztu. Bez poprawki zbycie z kosztem 0
    blokowałoby ten odpis."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek_id = _przyjmij_laptop(conn, wartosc_poczatkowa=Decimal("8000.00"), stawka_amortyzacji_roczna=Decimal("0.30"))
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-09')")
    conn.commit()
    srodki_trwale.zbadz_skladnik(
        conn, srodek_id, data_zbycia=date(2026, 10, 20), przyczyna="I", dokument="wycofanie",
        powod_innego="cele_osobiste",
    )

    assert srodki_trwale.odpis_po_zbyciu_w_koszcie(conn, srodek_id, "2026-09") is False

    kpir_zamkniecie.otworz_miesiac(conn, "2026-09", "odpis po zbyciu bez kosztu")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")

    odpis = conn.execute(
        "SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac = '2026-09'", (srodek_id,)
    ).fetchone()
    assert odpis is not None
    assert Decimal(odpis[0]) == Decimal("200.00")


def test_jpk_st_ostrzega_o_racie_w_koszcie_zbycia_trzecim_powodem(conn, cfg):
    """Ostrzeżenie ma trzy powody, a trzeci to „rata jest już w koszcie zbycia”. Ręcznie:
    laptop 8 000 zł, stawka 30 %, rata 8 000 × 0,30 / 12 = 200 zł. Wrzesień zamknięty bez odpisu, zbycie 20.10.2026
    odpłatne (przychód 0, koszt = wartość niezamortyzowana w KPiR), więc rata za wrzesień leży w koszcie zbycia i nie da się jej wpisać.
    W ostrzeżeniu ma być trzeci powód i wrześniowa rata nie może wejść do pliku."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek_id = _przyjmij_laptop(conn, wartosc_poczatkowa=Decimal("8000.00"), stawka_amortyzacji_roczna=Decimal("0.30"))
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-09')")
    conn.commit()
    srodki_trwale.zbadz_skladnik(
        conn, srodek_id, data_zbycia=date(2026, 10, 20), przyczyna="S", dokument="faktura sprzedaży",
        przychod=Decimal("500.00"),
    )

    wynik = st.generuj(conn, cfg, 2026, data_wytworzenia=_ZNACZNIK)

    assert len(wynik.ostrzezenia) == 1
    assert "rata jest już w koszcie zbycia" in wynik.ostrzezenia[0]
    assert "2026-09" in wynik.ostrzezenia[0]


def test_ponowna_generacja_st_zachowuje_poprzedni_plik(conn, cfg):
    """Druga generacja JPK_ST za ten sam rok nadpisuje `JPK_ST_2026.xml` nową treścią, a bajty
    pierwszej zostają w `JPK_ST_2026-poprzedni-1.xml`. Treść różni się przez `data_wytworzenia`
    w nagłówku XML."""
    oznacz_podmiot(conn)
    srodek_id = _przyjmij_laptop(conn)
    _dopisz_plan_do_grudnia(conn, srodek_id, 2026)
    pierwsza = uslugi_jpk.generuj_st(
        cfg,
        conn,
        2026,
        kontekst=kontekst_testowy("pierwsza generacja"),
        data_wytworzenia=_ZNACZNIK,
    )
    bajty_pierwszej = pierwsza.sciezka_xml.read_bytes()
    katalog = pierwsza.sciezka_xml.parent

    druga = uslugi_jpk.generuj_st(
        cfg,
        conn,
        2026,
        kontekst=kontekst_testowy("druga generacja"),
        data_wytworzenia=datetime(2027, 4, 21, 8, 0, 0),
    )

    assert druga.sciezka_xml == pierwsza.sciezka_xml
    assert druga.sciezka_xml.read_bytes() != bajty_pierwszej
    assert (katalog / "JPK_ST_2026-poprzedni-1.xml").read_bytes() == bajty_pierwszej
