"""Bramka zamknięcia miesiąca — `uslugi.rozliczenie
.waliduj_gotowosc_miesiaca`, wołana przez `uslugi.kpir
.zamknij_miesiac_i_eksportuj`.

Wcześniej `zamknij_miesiac` sprawdzał JEDEN warunek — czy miesiąc
nie jest już zamknięty — i zamykał księgę z otwartą, nierozstrzygniętą
próbą wysyłki do KSeF oraz z niepowiązanymi duplikatami dokumentów.
Zmierzone przed zmianą: `PRZESZŁO BEZ ODMOWY`, `czy_zamkniety = True`,
`otwarte próby KSeF NADAL = 1`.

Znaczenie tego stanu bierze się stąd, że zamknięcia miesiąca NIE DA SIĘ
COFNĄĆ — funkcji odwracającej program nie ma w żadnej postaci. Zamknięty
miesiąc z otwartą próbą to księga zamrożona w stanie, o którym program
sam wie, że jest niepewny; zamknięty duplikat to pozycja policzona dwa
razy, której nie da się już wycofać inaczej niż stornem.

Wcześniej bramki były DWIE: ta (wtedy `uslugi.kpir.odmow_gdy_niepewny`)
i `uslugi.rozliczenie.waliduj_gotowosc_miesiaca`, częściowo zbieżne.
Podpięcie obu naraz zmierzono: 6 failed — ten sam stan dostawał dwa różne
komunikaty, a furtka bywała nieosiągalna, bo druga brama rzucała
wcześniej. Została jedna; ten plik pilnuje, że przy scaleniu nic z niej
nie wypadło.

Testy wołają WARSTWĘ USŁUG, nie `kpir.zamkniecie` wprost — bramka z
założenia stoi tam, a nie w domenie (`kpir` nie może zależeć od `ksef`
ani od `dokumenty`)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import oznacz_podmiot

MIESIAC = "2026-07"

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "podatki": {"nip_pracodawcow": []},
        },
    )

def _wpis_w_ksiedze(conn: sqlite3.Connection, miesiac: str = MIESIAC) -> int:
    """Miesiąc musi mieć co zamykać — inaczej test mierzyłby zamknięcie
    pustego okresu, a nie działanie bramki."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES ('FZ-BLOKADY-1', 'F/1', '1112223344', 'Dostawca', '1122003017',
                  ?, ?, ?, ?, 100.0, 23.0, 123.0, 'PLN', 'x.xml', 'ok')
        """,
        (f"{miesiac}-15",) * 4,
    )
    conn.commit()
    wpis_id = kpir_model.zaksieguj_fakture_zakupu(
        conn, db.wymagany_lastrowid(cur), miesiac=miesiac
    ).wpis_id
    assert wpis_id is not None
    return wpis_id

def _otwarta_proba_ksef(conn: sqlite3.Connection, data_wystawienia: str | None) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia,
                                       data_sprzedazy, status)
        VALUES ('FV/2026/7', 2026, 7, ?, ?, 'robocza')
        """,
        (data_wystawienia, data_wystawienia),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.commit()
    with transakcja(conn):
        return ksef_proba.otworz_probe(conn, faktura_id, "FV/2026/7", "test")

def _dwa_dokumenty_o_tym_samym_numerze(
    conn: sqlite3.Connection, *, data: str = f"{MIESIAC}-15"
) -> tuple[int, int]:
    """Dwa dokumenty ZAKSIĘGOWANE (`encja_typ` wypełnione) o jednym
    numerze od jednego kontrahenta.

    Zaksięgowanie jest tu konieczne, a nie ozdobne: dokument leżący bez
    wpisu jest osobną, NIEOBCHODZALNĄ blokadą (`dokument_niezaksiegowany`)
    i przykryłby miękki sygnał duplikatu, o który chodzi w tych testach.
    Realizm na tym nie cierpi — dwa razy policzone zdarzenie to właśnie
    dwa dowody, które WESZŁY do księgi."""
    identyfikatory = []
    for i in (1, 2):
        cur = conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, hash_sha256, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'F/1', '1112223344', ?, ?, ?, 'recznie',
                    'faktura_zakupu', ?)
            """,
            (data, f"hash-blokady-{i}", f"plik{i}.pdf", i),
        )
        identyfikatory.append(db.wymagany_lastrowid(cur))
    conn.commit()
    return identyfikatory[0], identyfikatory[1]

def _blokady(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str = MIESIAC
) -> tuple[uslugi_rozliczenie.Problem, ...]:
    """Czysty odczyt tego, co bramka odmówi — to samo źródło, z którego
    ekran bierze powód wyszarzenia przycisku."""
    return tuple(
        p
        for p in uslugi_rozliczenie.stan_miesiaca(cfg, conn, okres).problemy
        if p.blokuje_zamkniecie
    )

def _kody(blokady) -> list[str]:
    return [b.kod for b in blokady]

# --- 1. czysty odczyt: co widzi ekran -----------------------------------

def test_czysty_miesiac_nie_ma_zadnych_blokad(cfg, conn: sqlite3.Connection):
    """Twierdzenie POZYTYWNE po drugiej stronie: bramka nie blokuje
    wszystkiego jak leci. Bez tego testu „nie ma blokady X" przechodziłoby
    także wtedy, gdyby bramka odmawiała zawsze."""
    _wpis_w_ksiedze(conn)
    assert _blokady(cfg, conn) == ()

def test_otwarta_proba_ksef_jest_blokada_nieobchodzalna(cfg, conn: sqlite3.Connection):
    _wpis_w_ksiedze(conn)
    proba_id = _otwarta_proba_ksef(conn, f"{MIESIAC}-20")

    blokady = _blokady(cfg, conn)

    assert _kody(blokady) == ["ksef_otwarta_proba"]
    (blokada,) = blokady
    assert blokada.obchodzalna is False
    # Komunikat ma mówić, CO blokuje i KTÓRYM poleceniem to rozstrzygnąć —
    # nie „operacja niedozwolona".
    assert "FV/2026/7" in blokada.numer_dokumentu
    assert f"ksef rozstrzygnij --proba {proba_id}" in blokada.rozwiazanie

def test_duplikat_dokumentu_jest_blokada_obchodzalna(cfg, conn: sqlite3.Connection):
    _wpis_w_ksiedze(conn)
    pierwszy, drugi = _dwa_dokumenty_o_tym_samym_numerze(conn)

    blokady = _blokady(cfg, conn)

    assert _kody(blokady) == ["duplikat_dokumentu"]
    (blokada,) = blokady
    assert blokada.obchodzalna is True
    assert str(pierwszy) in blokada.opis and str(drugi) in blokada.opis
    assert "dokumenty wersje" in blokada.rozwiazanie

def test_duplikat_blokuje_zamkniecie_ale_nie_wysylke(cfg, conn: sqlite3.Connection):
    """Trzy pola `Problem` są ortogonalne. Miękki duplikat NIE MOŻE
    blokować wysyłki: `waliduj_gotowosc_wysylki` furtki nie ma i mieć nie
    powinna (deklaracji do urzędu nie da się cofnąć), więc sygnał, którego
    program nie umie rozstrzygnąć sam, zamknąłby drogę do urzędu bez
    wyjścia."""
    _wpis_w_ksiedze(conn)
    _dwa_dokumenty_o_tym_samym_numerze(conn)

    (blokada,) = _blokady(cfg, conn)
    assert blokada.blokuje_zamkniecie is True
    assert blokada.blokuje_wysylke is False

    uslugi_rozliczenie.waliduj_gotowosc_wysylki(cfg, conn, MIESIAC)  # cicho

def test_rozstrzygnieta_proba_juz_nie_blokuje(cfg, conn: sqlite3.Connection):
    """Blokada ma znikać po rozstrzygnięciu — inaczej instrukcja
    z komunikatu prowadziłaby donikąd."""
    _wpis_w_ksiedze(conn)
    _otwarta_proba_ksef(conn, f"{MIESIAC}-20")
    assert _kody(_blokady(cfg, conn)) == ["ksef_otwarta_proba"]

    conn.execute(
        "UPDATE proba_wysylki_ksef SET zakonczono_ts = '2026-07-21T10:00:00Z', "
        "wynik = 'przyjeta' WHERE zakonczono_ts IS NULL"
    )
    conn.commit()

    assert _blokady(cfg, conn) == ()

def test_proba_z_innego_miesiaca_nie_blokuje_tego(cfg, conn: sqlite3.Connection):
    _wpis_w_ksiedze(conn)
    _otwarta_proba_ksef(conn, "2026-08-20")

    assert _blokady(cfg, conn) == ()
    assert _kody(_blokady(cfg, conn, "2026-08")) == ["ksef_otwarta_proba"]

def test_proba_bez_daty_wystawienia_blokuje_kazdy_miesiac(
    cfg, conn: sqlite3.Connection
):
    """Skoro program nie wie, do którego okresu ta faktura należy, to nie
    wie też, czy wolno mu zamknąć TEN. Deadlocku nie ma — blokada jest
    rozstrzygalna poleceniem."""
    _wpis_w_ksiedze(conn)
    _otwarta_proba_ksef(conn, None)

    assert _kody(_blokady(cfg, conn)) == ["ksef_otwarta_proba"]
    assert _kody(_blokady(cfg, conn, "2026-12")) == ["ksef_otwarta_proba"]

def test_powiazane_wersje_nie_sa_duplikatem(cfg, conn: sqlite3.Connection):
    """Korekta o tym samym numerze to jeden łańcuch, nie dwa dowody tego
    samego zdarzenia. Bez tego wykluczenia KAŻDA korekta blokowałaby
    zamknięcie miesiąca.

    To jest ta jedna rzecz, której przy przeprowadzce zapytania do
    `uslugi.dokumenty.mozliwe_duplikaty_okresu` nie wolno było zgubić."""
    _wpis_w_ksiedze(conn)
    pierwszy, drugi = _dwa_dokumenty_o_tym_samym_numerze(conn)
    assert _kody(_blokady(cfg, conn)) == ["duplikat_dokumentu"]

    conn.execute(
        "UPDATE dokument SET poprzednia_wersja_id = ? WHERE id = ?", (pierwszy, drugi)
    )
    conn.commit()

    assert _blokady(cfg, conn) == ()

def test_duplikat_z_innego_miesiaca_nie_blokuje_tego(cfg, conn: sqlite3.Connection):
    _wpis_w_ksiedze(conn)
    _dwa_dokumenty_o_tym_samym_numerze(conn, data="2026-08-15")

    assert _blokady(cfg, conn) == ()
    assert _kody(_blokady(cfg, conn, "2026-08")) == ["duplikat_dokumentu"]

def test_duplikat_bez_daty_liczy_sie_do_kazdego_miesiaca(
    cfg, conn: sqlite3.Connection
):
    """`dokument.data_dokumentu` jest NULLowalna (migracja 0019). Warunku
    NIEPOTWIERDZONEGO nie wolno policzyć jako spełniony: skoro program nie
    wie, do którego miesiąca te dwa dowody należą, to nie wie też, że
    zamykany miesiąc jest od nich wolny. Ta sama zasada, co w
    `_nalezy_do_okresu`."""
    _wpis_w_ksiedze(conn)
    conn.execute("UPDATE dokument SET data_dokumentu = NULL WHERE 1 = 1")
    _dwa_dokumenty_o_tym_samym_numerze(conn)
    conn.execute("UPDATE dokument SET data_dokumentu = NULL WHERE 1 = 1")
    conn.commit()

    assert _kody(_blokady(cfg, conn)) == ["duplikat_dokumentu"]
    assert _kody(_blokady(cfg, conn, "2026-12")) == ["duplikat_dokumentu"]

def test_nierozstrzygnieta_wysylka_jpk_za_ten_okres_blokuje(
    cfg, conn: sqlite3.Connection
):
    _wpis_w_ksiedze(conn)
    conn.execute(
        """
        INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw,
            p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty,
            p_53_nadwyzka_naliczonego, p_62_do_przeniesienia)
        VALUES (?, 'v7m.xml', '0', '0', '0', '0', '0', '0')
        """,
        (MIESIAC,),
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES (?, 'prod', 'token_eus')",
        (MIESIAC,),
    )
    conn.commit()

    blokady = _blokady(cfg, conn)

    assert _kody(blokady) == ["jpk_otwarta_proba"]
    assert blokady[0].obchodzalna is False

def test_nierozstrzygnieta_wysylka_jpk_na_bramce_testowej_nie_blokuje(
    cfg, conn: sqlite3.Connection
):
    """Przerwana próba na bramce testowej nie mówi nic o deklaracji w urzędzie."""
    _wpis_w_ksiedze(conn)
    conn.execute(
        """
        INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw,
            p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty,
            p_53_nadwyzka_naliczonego, p_62_do_przeniesienia)
        VALUES (?, 'v7m.xml', '0', '0', '0', '0', '0', '0')
        """,
        (MIESIAC,),
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES (?, 'test', 'token_eus')",
        (MIESIAC,),
    )
    conn.commit()

    assert "jpk_otwarta_proba" not in _kody(_blokady(cfg, conn))

# --- 2. odmowa: co robi bramka ------------------------------------------

def test_zamkniecie_odmawia_przy_otwartej_probie(cfg, conn, kontekst):
    """To jest dokładnie stan zmierzony przed zmianą — wtedy przechodził."""
    _wpis_w_ksiedze(conn)
    _otwarta_proba_ksef(conn, f"{MIESIAC}-20")

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as awaria:
        uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, MIESIAC, kontekst=kontekst)

    assert "ksef rozstrzygnij --proba" in str(awaria.value)
    # Blokady czytane z tego samego zrodla, ktore bramka odmowy uzywa
    # (`stan_miesiaca`) — scalona klasa odmowy niesie juz tylko tresc.
    assert _kody(_blokady(cfg, conn)) == ["ksef_otwarta_proba"]
    # Twierdzenie pozytywne o skutku, nie o braku wyjątku: miesiąc został
    # otwarty i nie ma pieczęci.
    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is False
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM zamkniecie_miesiaca WHERE okres = ?", (MIESIAC,)
        ).fetchone()[0]
        == 0
    )
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM kpir_wpis WHERE miesiac = ? AND miesiac_zamkniety = 1",
            (MIESIAC,),
        ).fetchone()[0]
        == 0
    )

def test_zamkniecie_odmawia_przy_duplikacie(cfg, conn, kontekst):
    _wpis_w_ksiedze(conn)
    _dwa_dokumenty_o_tym_samym_numerze(conn)

    with pytest.raises(uslugi_rozliczenie.RozliczenieError):
        uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, MIESIAC, kontekst=kontekst)

    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is False

def test_czysty_miesiac_zamyka_sie_normalnie(cfg, conn, kontekst):
    """Bramka nie może zablokować zwykłego zamknięcia — bez tego
    twierdzenia wszystkie odmowy wyżej przechodziłyby także przy bramce
    odmawiającej zawsze."""
    _wpis_w_ksiedze(conn)

    eksport = uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, MIESIAC, kontekst=kontekst
    )

    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is True
    assert eksport

# --- 0. zły format okresu nie dochodzi do pieczęci ----------------------

@pytest.mark.parametrize("okres", ["2026-3", "2026-13", "2026/07", "2026-07 "])
def test_brama_odmawia_zlego_formatu_okresu(cfg, conn, okres):
    """`2026-3` przechodziło porównanie napisów: blokady nie widziały wpisów marca,
    a pieczęć zapisywała się na miesiąc, którego nie ma."""
    with pytest.raises(KpirError) as odmowa:
        uslugi_rozliczenie.waliduj_gotowosc_miesiaca(cfg, conn, okres)

    assert odmowa.value.kod == "kpir.miesiac_format"


def test_zamkniecie_zlego_formatu_nie_pieczetuje(cfg, conn, kontekst):
    with pytest.raises(KpirError) as odmowa:
        uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, "2026-3", kontekst=kontekst)

    assert odmowa.value.kod == "kpir.miesiac_format"
    assert conn.execute("SELECT COUNT(*) FROM zamkniecie_miesiaca").fetchone()[0] == 0


def test_pieczec_bez_bramki_odmawia_zlego_formatu(conn):
    """`kpir.zamkniecie.zamknij_miesiac` wołany wprost (z pominięciem bramki) też
    odmawia złego okresu i nie zostawia wiersza pieczęci."""
    with pytest.raises(KpirError) as odmowa:
        kpir_zamkniecie.zamknij_miesiac(conn, "2026-3")

    assert odmowa.value.kod == "kpir.miesiac_format"
    assert conn.execute("SELECT COUNT(*) FROM zamkniecie_miesiaca").fetchone()[0] == 0


# --- 3. furtka: obejście z jawnym śladem --------------------------------

def test_furtka_nie_przepuszcza_otwartej_proby(cfg, conn, kontekst):
    """Rozstrzygnięcie w sprawie furtki: obejść wolno wyłącznie miękki
    sygnał. Otwarta próba wysyłki ma własne polecenie rozstrzygające i
    druga furtka przepuściłaby miesiąc BEZ zapisania, jaki był stan
    faktury w KSeF."""
    _wpis_w_ksiedze(conn)
    _otwarta_proba_ksef(conn, f"{MIESIAC}-20")

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as awaria:
        uslugi_kpir.zamknij_miesiac_i_eksportuj(
            cfg,
            conn,
            MIESIAC,
            kontekst=kontekst,
            mimo_ostrzezen=True,
            uzasadnienie="wiem lepiej",
        )

    assert "nie da się pominąć" in str(awaria.value)
    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is False

def test_furtka_nie_przepuszcza_nieobchodzalnej_obok_obchodzalnej(cfg, conn, kontekst):
    """Blokada nieobchodzalna nie daje się przemycić w towarzystwie
    obchodzalnej: gdyby furtka patrzyła na „czy JAKAŚ blokada jest
    obchodzalna", jeden duplikat przepuszczałby otwartą próbę wysyłki."""
    _wpis_w_ksiedze(conn)
    _dwa_dokumenty_o_tym_samym_numerze(conn)
    _otwarta_proba_ksef(conn, f"{MIESIAC}-20")

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as awaria:
        uslugi_kpir.zamknij_miesiac_i_eksportuj(
            cfg,
            conn,
            MIESIAC,
            kontekst=kontekst,
            mimo_ostrzezen=True,
            uzasadnienie="obejrzałem oba skany",
        )

    assert "nie da się pominąć" in str(awaria.value)
    assert sorted(_kody(_blokady(cfg, conn))) == [
        "duplikat_dokumentu",
        "ksef_otwarta_proba",
    ]
    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is False

def test_furtka_bez_uzasadnienia_odmawia(cfg, conn, kontekst):
    _wpis_w_ksiedze(conn)
    _dwa_dokumenty_o_tym_samym_numerze(conn)

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as awaria:
        uslugi_kpir.zamknij_miesiac_i_eksportuj(
            cfg, conn, MIESIAC, kontekst=kontekst, mimo_ostrzezen=True
        )

    assert "wymaga uzasadnienia" in str(awaria.value)
    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is False

def test_furtka_z_uzasadnieniem_zamyka_i_zostawia_slad_w_dzienniku(cfg, conn, kontekst):
    """Furtka bez śladu byłaby cichym obejściem reguły. Ślad ma nieść
    OBA fakty: że zamknięto wbrew ostrzeżeniu i JAKIEMU."""
    _wpis_w_ksiedze(conn)
    pierwszy, drugi = _dwa_dokumenty_o_tym_samym_numerze(conn)

    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg,
        conn,
        MIESIAC,
        kontekst=kontekst,
        mimo_ostrzezen=True,
        uzasadnienie="obejrzałem oba skany, to dwie różne dostawy",
    )

    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is True

    slady = [
        w
        for w in dziennik.wpisy(conn, encja="zamkniecie_miesiaca")
        if w["operacja"] == "zamkniecie_miesiaca.mimo_ostrzezen"
    ]
    assert len(slady) == 1
    dane_po = slady[0]["dane_po"]
    assert "obejrzałem oba skany, to dwie różne dostawy" in dane_po
    assert "duplikat_dokumentu" in dane_po
    assert str(pierwszy) in dane_po and str(drugi) in dane_po

def test_bez_furtki_dziennik_nie_dostaje_sladu_obejscia(cfg, conn, kontekst):
    """Dopełnienie testu wyżej: ślad ma powstawać TYLKO przy obejściu.
    Twierdzenie jest pozytywne po obu stronach — zwykłe zamknięcie ma
    swój własny wpis `zamkniecie_miesiaca`, a wpisu o obejściu nie ma."""
    _wpis_w_ksiedze(conn)

    uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, MIESIAC, kontekst=kontekst)

    operacje = [w["operacja"] for w in dziennik.wpisy(conn, encja="zamkniecie_miesiaca")]
    assert "zamkniecie_miesiaca" in operacje
    assert "zamkniecie_miesiaca.mimo_ostrzezen" not in operacje

def test_walidator_sam_nie_pisze_do_dziennika(cfg, conn):
    """`waliduj_gotowosc_miesiaca` jest CICHA także przy obejściu — pisze
    dopiero wołający, w tej samej transakcji co pieczęć. Gdyby pisała
    sama, ekran nie mógłby jej zawołać po to, żeby wyszarzyć przycisk:
    rysowanie okna mutowałoby bazę."""
    _wpis_w_ksiedze(conn)
    _dwa_dokumenty_o_tym_samym_numerze(conn)

    obchodzone = uslugi_rozliczenie.waliduj_gotowosc_miesiaca(
        cfg, conn, MIESIAC, mimo_ostrzezen=True, uzasadnienie="sprawdziłem"
    )

    assert _kody(obchodzone) == ["duplikat_dokumentu"]
    assert dziennik.wpisy(conn, encja="zamkniecie_miesiaca") == []
    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is False

def test_odmowa_wycofuje_wszystko_razem(cfg, conn, kontekst, monkeypatch):
    """Ślad obejścia i zamknięcie idą w jednej transakcji. Duplikat jest blokadą obchodzalną, więc furtka
    przechodzi i ślad powstaje; zamknięcie pada dopiero PO jego zapisie. Ślad ma wtedy zniknąć razem z nim.
    Bez transakcji zostałby w dzienniku po zamknięciu, które się nie udało."""
    _wpis_w_ksiedze(conn)
    _dwa_dokumenty_o_tym_samym_numerze(conn)
    w_chwili_awarii: list[list[str]] = []

    def _awaria_zamkniecia(conn, okres):
        w_chwili_awarii.append(
            [w["operacja"] for w in dziennik.wpisy(conn, encja="zamkniecie_miesiaca")]
        )
        raise KpirError("symulowana awaria po zapisie śladu", kod="test.awaria")

    monkeypatch.setattr(kpir_zamkniecie, "zamknij_miesiac", _awaria_zamkniecia)

    with pytest.raises(KpirError):
        uslugi_kpir.zamknij_miesiac_i_eksportuj(
            cfg,
            conn,
            MIESIAC,
            kontekst=kontekst,
            mimo_ostrzezen=True,
            uzasadnienie="duplikat sprawdzony, to dwie różne dostawy",
        )

    assert w_chwili_awarii == [["zamkniecie_miesiaca.mimo_ostrzezen"]]
    assert dziennik.wpisy(conn, encja="zamkniecie_miesiaca") == []
    assert kpir_zamkniecie.czy_zamkniety(conn, MIESIAC) is False


def test_otwarta_proba_ksef_odmawia_bez_sladu(cfg, conn, kontekst):
    """Otwarta próba wysyłki do KSeF to twarda blokada: furtka jej nie obchodzi i nic nie zostaje w dzienniku."""
    _wpis_w_ksiedze(conn)
    _dwa_dokumenty_o_tym_samym_numerze(conn)
    _otwarta_proba_ksef(conn, f"{MIESIAC}-20")

    with pytest.raises(uslugi_rozliczenie.RozliczenieError):
        uslugi_kpir.zamknij_miesiac_i_eksportuj(
            cfg,
            conn,
            MIESIAC,
            kontekst=kontekst,
            mimo_ostrzezen=True,
            uzasadnienie="próba obejścia twardej blokady",
        )

    assert dziennik.wpisy(conn, encja="zamkniecie_miesiaca") == []


def test_brama_odmawia_miesiaca_przed_poczatkiem_ksiegi(cfg, conn, kontekst):
    """Księga zaczyna się 14.07.2026 (`cfg`), więc `2026-06` nie ma czego zamknąć. Ekran odmawia tego
    od dawna (`poza_zakresem_ksiegi`); bramka przepuszczała, a pieczęci nie da się cofnąć.
    Dowód po stronie zapisu: zero wierszy w `zamkniecie_miesiaca`.
    """
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, "2026-06", kontekst=kontekst)

    assert odmowa.value.kod == "rozliczenie.miesiac_poza_zakresem"
    assert conn.execute("SELECT COUNT(*) FROM zamkniecie_miesiaca").fetchone()[0] == 0


def test_otwarcie_miesiaca_ze_zlozonym_jpk_v7m_ostrzega_o_korekcie(cfg, conn, kontekst):
    """Otwarcie zamkniętego miesiąca otwiera też rejestr VAT tego miesiąca. Gdy JPK_V7M za
    okres jest złożony, wynik usługi ma zdanie o korekcie, a bez złożenia zdania nie ma. Ręcznie: jeden wpis kosztowy
    za lipiec, bez odpisu i bez korekty, więc otwarcie nie zmienia kwot, a zmienia tylko zdanie w `ostrzezenia`."""
    _wpis_w_ksiedze(conn)
    uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, MIESIAC, kontekst=kontekst)
    # `proba_wysylki_jpk.okres` wskazuje deklarację JPK_V7M (klucz obcy), więc deklaracja za miesiąc musi istnieć przed próbą.
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'x.xml', '0', '0', '0', '0', '0', '0')",
        (MIESIAC,),
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, wynik, numer_referencyjny) "
        "VALUES (?, 'prod', 'token_eus', 'przetworzone', 'NR-V7M-2026-07')",
        (MIESIAC,),
    )
    conn.commit()

    wynik = uslugi_kpir.otworz_miesiac_i_eksportuj(
        cfg, conn, MIESIAC, powod="spóźniona faktura", kontekst=kontekst
    )

    assert wynik.pliki
    assert len(wynik.ostrzezenia) == 1
    assert "JPK_V7M za 2026-07 jest już złożony" in wynik.ostrzezenia[0]
    assert "korektę JPK_V7M" in wynik.ostrzezenia[0]


def test_otwarcie_miesiaca_bez_zlozonego_jpk_v7m_nie_ostrzega(cfg, conn, kontekst):
    """Kontrola negatywna do poprzedniego testu: bez złożenia JPK za okres `ostrzezenia` jest puste."""
    _wpis_w_ksiedze(conn)
    uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, MIESIAC, kontekst=kontekst)

    wynik = uslugi_kpir.otworz_miesiac_i_eksportuj(
        cfg, conn, MIESIAC, powod="spóźniona faktura", kontekst=kontekst
    )

    assert wynik.ostrzezenia == ()
