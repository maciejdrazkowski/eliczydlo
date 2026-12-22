"""Testy `podatki.ubezpieczenie` (ekran 22, migracja 0026) — osoby
ubezpieczone, okresy podlegania, zakres składek i ulgi. Blokady
nakładania okresów i unikalności PESEL-u siedzą w schemacie (migracja
0026); te testy dowodzą czytelnego tłumaczenia kolizji."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import pytest

from eliczydlo.core import db
from eliczydlo.podatki import pit37, wplaty
from eliczydlo.podatki import ubezpieczenie as ub

#: Dzień, od którego liczy się „trwa” (koniec w tym dniu lub później to jeszcze trwanie). Stały, bez zegara.
DZIS = date(2026, 12, 22)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _osoba(conn, **nadpisz):
    pola = dict(imie="Jan", nazwisko="Kowalski", pesel="12345678903", rola="wlasciciel")
    pola.update(nadpisz)
    return ub.zapisz_ubezpieczonego(conn, **pola)


def _okres(conn, uid, **nadpisz):
    pola = dict(
        ubezpieczony_id=uid,
        kod_tytulu="05 11 00",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("zdrowotne",),
        podstawa_deklarowana=None,
    )
    pola.update(nadpisz)
    return ub.zapisz_okres(conn, **pola)


def test_zapisz_ubezpieczonego_zwraca_id(tmp_path, conn):
    uid = _osoba(conn)
    lista = ub.lista_ubezpieczonych(conn)
    assert len(lista) == 1
    assert lista[0].id == uid
    assert lista[0].pesel == "12345678903"


def test_pesel_z_bledna_cyfra_kontrolna_odmawia_przy_zapisie(tmp_path, conn):
    # Ręcznie: w 87010112345 cyfry 8701011234 z wagami 1,3,7,9,1,3,7,9,1,3 dają sumę 81, reszta 1,
    # cyfra kontrolna 10 - 1 = 9. W numerze jest 5, więc to literówka: osoba nie trafia do kartoteki.
    with pytest.raises(NieprawidloweDaneError, match="cyfrę kontrolną"):
        _osoba(conn, pesel="87010112345")
    assert ub.lista_ubezpieczonych(conn) == ()


def test_pesel_z_poprawna_cyfra_kontrolna_przechodzi_przy_zapisie(tmp_path, conn):
    # Ta sama suma 81 daje cyfrę kontrolną 9, więc 87010112349 zapisuje się.
    _osoba(conn, pesel="87010112349")
    assert ub.lista_ubezpieczonych(conn)[0].pesel == "87010112349"


def test_duplikat_pesel_rzuca_czytelny_blad(tmp_path, conn):
    _osoba(conn, pesel="12345678903")
    with pytest.raises(PodatkiError, match="123456"):
        _osoba(conn, imie="Inny", nazwisko="Inny", pesel="12345678903")


def test_maskuj_pesel_pokazuje_szesc_pierwszych_cyfr(tmp_path, conn):
    assert ub.maskuj_pesel("87010112345") == "870101•••••"
    assert ub.maskuj_pesel("87010112345").count("•") == 5


def test_zapisz_okres_normalizuje_kod_tytulu(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid, kod_tytulu="05 11 00")

    okres = ub.okresy_osoby(conn, uid)[0]
    assert okres.id == oid
    assert okres.kod_tytulu == "051100"


def test_zapisz_okres_z_kodem_bez_spacji_daje_ten_sam_wynik(tmp_path, conn):
    uid = _osoba(conn)
    _okres(conn, uid, kod_tytulu="051100")

    assert ub.okresy_osoby(conn, uid)[0].kod_tytulu == "051100"


def test_zakres_skladek_zwraca_dokladnie_zapisane(tmp_path, conn):
    uid = _osoba(conn)
    _okres(conn, uid, zakres_skladek=("zdrowotne", "emerytalne", "rentowe"))

    okres = ub.okresy_osoby(conn, uid)[0]
    assert set(okres.zakres_skladek) == {"zdrowotne", "emerytalne", "rentowe"}


@pytest.mark.parametrize(
    ("wejscie", "w_bazie"),
    [("5652,00", "5652.00"), ("4 806,00", "4806.00"), ("5652,00 zł", "5652.00")],
)
def test_podstawa_deklarowana_z_przecinkiem_zapisuje_kwote_do_grosza(tmp_path, conn, wejscie, w_bazie):
    """Przecinek jest separatorem dziesiętnym jak w reszcie kwot. Ręcznie: „5652,00” to 5652.00,
    „4 806,00” (spacja tysięcy) to 4806.00, „5652,00 zł” to 5652.00. Bez poprawki każde z tych wejść
    odmawiało, bo `Decimal` nie czyta przecinka."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, podstawa_deklarowana=wejscie)
    assert conn.execute(
        "SELECT podstawa_deklarowana FROM okres_ubezpieczenia WHERE id = ?", (oid,)
    ).fetchone()[0] == w_bazie


def test_okres_bez_zakresu_skladek_odmawia(tmp_path, conn):
    uid = _osoba(conn)
    with pytest.raises(NieprawidloweDaneError, match="przynajmniej jeden"):
        _okres(conn, uid, zakres_skladek=())


def test_nakladajace_sie_okresy_tej_samej_osoby_odmawiaja(tmp_path, conn):
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30))

    with pytest.raises(PodatkiError, match="nachodzi"):
        _okres(conn, uid, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)


def test_obowiazujacy_okres_brak_rzuca_blad(tmp_path, conn):
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2026, 6, 1), obowiazuje_do=None)

    with pytest.raises(PodatkiError, match="2026-01-01"):
        ub.obowiazujacy_okres(conn, ubezpieczony_id=uid, na_dzien=date(2026, 1, 1))


def test_obowiazujacy_okres_znajduje_otwarty(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)

    okr = ub.obowiazujacy_okres(conn, ubezpieczony_id=uid, na_dzien=date(2030, 1, 1))
    assert okr.id == oid


def test_ulga_na_start_w_granicy_szesciu_miesiecy_przechodzi(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 1, 13),
        obowiazuje_do=date(2026, 7, 12),
        podstawa_prawna="art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
        byly_pracodawca=False,
    )
    assert ulga_id > 0


def test_ulga_na_start_dluzsza_niz_szesc_miesiecy_odmawia(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    with pytest.raises(NieprawidloweDaneError, match="6 miesięcy"):
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 13),
            obowiazuje_do=date(2026, 7, 14),
            podstawa_prawna="art. 18 ust. 1",
            byly_pracodawca=False,
        )


def test_ulga_na_start_bez_daty_konca_odmawia(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    with pytest.raises(NieprawidloweDaneError, match="bezterminowo"):
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 13),
            obowiazuje_do=None,
            podstawa_prawna="art. 18 ust. 1",
            byly_pracodawca=False,
        )


def test_ulga_na_start_bez_odpowiedzi_o_pracodawce_odmawia(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 13),
            obowiazuje_do=date(2026, 7, 12),
            podstawa_prawna="art. 18 ust. 1",
            byly_pracodawca=None,
        )
    assert blad.value.kod == "podatki.ulga_bez_odpowiedzi"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_ulga_na_start_dla_bylego_pracodawcy_odmawia(tmp_path, conn):
    """Odpowiedź „tak” wyłącza ulgę i nie zostawia wiersza w kartotece."""
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 13),
            obowiazuje_do=date(2026, 7, 12),
            podstawa_prawna="art. 18 ust. 1",
            byly_pracodawca=True,
        )
    assert blad.value.kod == "podatki.ulga_byly_pracodawca"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_preferencje_odmawiaja_po_okresie_skonczonym_mniej_niz_60_miesiecy_temu(tmp_path, conn):
    """Poprzedni okres skończył się 30.06.2025, a nowy zaczyna się 1.01.2026: od tej
    daty do końca okresu poprzedniego jest 6 miesięcy, mniej niż 60 (art. 18a ust. 2
    pkt 1 u.s.u.s.)."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2024, 1, 1), obowiazuje_do=date(2025, 6, 30), kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), kod_tytulu="05 70 00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="preferencyjne_skladki",
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=None,
            podstawa_prawna="art. 18a ust. 1",
            byly_pracodawca=False,
        )
    assert blad.value.kod == "podatki.ulga_przerwa_60_miesiecy"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_preferencje_przechodza_po_przerwie_ponad_60_miesiecy(tmp_path, conn):
    """Poprzedni okres skończył się 30.06.2019, czyli ponad 60 miesięcy przed 1.01.2026."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2018, 1, 1), obowiazuje_do=date(2019, 6, 30), kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), kod_tytulu="05 70 00")

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )
    zapis = ub.ulgi_okresu(conn, oid)[0]
    assert zapis.id == ulga_id
    assert zapis.byly_pracodawca is False


def test_maly_zus_plus_nie_przyjmuje_odpowiedzi_o_pracodawce(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid, kod_tytulu="05 90 00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="maly_zus_plus",
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=None,
            podstawa_prawna="art. 18c",
            byly_pracodawca=True,
        )
    assert blad.value.kod == "podatki.ulga"


def test_inny_rodzaj_ulgi_nie_podlega_limitowi_szesciu_miesiecy(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
        byly_pracodawca=None,
    )
    assert ulga_id > 0
    assert ub.ulgi_okresu(conn, oid)[0].rodzaj == "maly_zus_plus"


# --- zbieg_tytulow_w_roku: granice roku i stanu właściciela (kontrola LOW) -----


PELNY_ZAKRES = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")


def _wlasciciel_z_okresem(
    conn,
    *,
    od: date,
    do: date | None,
    kod: str = "05 10 00",
    aktywny: bool = True,
    zakres: tuple[str, ...] = ("zdrowotne",),
    podstawa_deklarowana: str | None = None,
    podstawa_er_z_etatu: str | None = None,
) -> None:
    uid = ub.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    ub.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu=kod,
        obowiazuje_od=od,
        obowiazuje_do=do,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=podstawa_deklarowana,
        zakres_skladek=zakres,
    )
    if podstawa_er_z_etatu is not None:
        ub.zapisz_podstawe_etatu(
            conn,
            ubezpieczony_id=uid,
            miesiac_od=od.strftime("%Y-%m"),
            miesiac_do=do.strftime("%Y-%m") if do else None,
            kwota=Decimal(podstawa_er_z_etatu),
        )
    if not aktywny:
        conn.execute("UPDATE ubezpieczony SET aktywny = 0 WHERE id = ?", (uid,))


@pytest.mark.parametrize(
    ("od", "do", "oczekiwane"),
    [
        # Okres kończy się 31.12 roku poprzedniego: nie przecina 2026.
        (date(2025, 1, 1), date(2025, 12, 31), False),
        # Okres zaczyna się 1.01 roku następnego: nie przecina 2026.
        (date(2027, 1, 1), None, False),
        # Okres pełnego roku 2026: przecina.
        (date(2026, 1, 1), date(2026, 12, 31), True),
        # Okres obowiązujący od 31.12 2026 (jeden dzień roku): przecina.
        (date(2026, 12, 31), None, True),
        # Okres obowiązujący do 1.01 2026 (jeden dzień roku): przecina.
        (date(2025, 6, 1), date(2026, 1, 1), True),
        # Okres obowiązuje bezterminowo od 2025: przecina.
        (date(2025, 6, 1), None, True),
    ],
)
def test_zbieg_w_roku_granice_okresu(conn, od: date, do: date | None, oczekiwane: bool):
    """Okres przecina rok, gdy zaczyna się do 31.12 tego roku i kończy się od
    1.01 tego roku (albo jest bezterminowy). Ręcznie: 2026-01-01 .. 2026-12-31."""
    _wlasciciel_z_okresem(conn, od=od, do=do)

    assert ub.zbieg_tytulow_w_roku(conn, 2026) is oczekiwane


def test_zbieg_bez_wlasciciela_albo_przy_nieaktywnym_nie_przecina(conn):
    """Okres 05 10 należy do właściciela. Nieaktywny właściciel nie daje zbiegu."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=None, aktywny=False)

    assert ub.zbieg_tytulow_w_roku(conn, 2026) is False


def test_zbieg_pusta_baza_to_brak_zbiegu(conn):
    assert ub.zbieg_tytulow_w_roku(conn, 2026) is False


def test_jdg_0510_bez_etatu_z_pelnym_zus_nie_jest_zbiegiem(conn):
    """Kod 05 10 sam nie wystarcza: pełny ZUS z podstawą (60% prognozy 2026,
    5 652,00 zł) i bez etatu to nie zbieg, więc nie ma wymogu PIT-11."""
    _wlasciciel_z_okresem(
        conn,
        od=date(2026, 1, 1),
        do=None,
        zakres=PELNY_ZAKRES,
        podstawa_deklarowana="5652.00",
    )

    assert ub.zbieg_tytulow_w_roku(conn, 2026) is False


def test_jdg_0510_ze_skladka_tylko_zdrowotna_bez_podstawy_to_zbieg(conn):
    """Zakres wyłącznie zdrowotny bez zapisanej podstawy znaczy zbieg z etatem."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=None, zakres=("zdrowotne",))

    assert ub.zbieg_tytulow_w_roku(conn, 2026) is True


def test_zbieg_podstawa_z_etatu_liczy_sie_tylko_w_miesiacach_okresu(conn):
    """Okno podstawy z etatu sprzed okresu 0510 nie tworzy zbiegu, a okno od jego pierwszego
    miesiąca już tak (zbieg liczy się miesiącem, nie całym rokiem)."""
    _wlasciciel_z_okresem(conn, od=date(2026, 7, 1), do=None, zakres=PELNY_ZAKRES)
    uid = conn.execute("SELECT id FROM ubezpieczony WHERE rola = 'wlasciciel'").fetchone()[0]
    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do="2026-03", kwota=Decimal("3000.00")
    )

    assert ub.zbieg_tytulow_w_roku(conn, 2026) is False

    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("3000.00")
    )

    assert ub.zbieg_tytulow_w_roku(conn, 2026) is True


def test_jdg_0510_z_podstawa_z_etatu_to_zbieg(conn):
    """Zapisana podstawa emerytalna i rentowa z etatu (art. 9 ust. 1a u.s.u.s.)
    znaczy zbieg, nawet gdy zakres składek jest pełny."""
    _wlasciciel_z_okresem(
        conn,
        od=date(2026, 1, 1),
        do=None,
        zakres=PELNY_ZAKRES,
        podstawa_deklarowana="5652.00",
        podstawa_er_z_etatu="3000.00",
    )

    assert ub.zbieg_tytulow_w_roku(conn, 2026) is True


def test_inny_kod_tytulu_z_zakresem_zdrowotnym_nie_jest_zbiegiem_0510(conn):
    """Zbieg dotyczy tylko kodu 05 10; 05 12 z zakresem zdrowotnym to inna sprawa."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=None, kod="05 12 00", zakres=("zdrowotne",))

    assert ub.zbieg_tytulow_w_roku(conn, 2026) is False


def test_jdg_0510_bez_etatu_z_pelnym_zus_nie_wymaga_pit11_w_skladniku_skali(conn):
    """Zeznanie JDG bez etatu nie odmawia z powodu braku PIT-11: skladnik
    z pracy to zero, a nie odmowa (`podatki.brak_pit11_umowa_o_prace`)."""
    _wlasciciel_z_okresem(
        conn,
        od=date(2026, 1, 1),
        do=None,
        zakres=PELNY_ZAKRES,
        podstawa_deklarowana="5652.00",
    )

    skladnik = pit37.skladnik_skali(conn, 2026)

    assert skladnik.podstawa == Decimal("0")
    assert skladnik.zaliczki == Decimal("0")


def test_jdg_0510_ze_zbiegiem_bez_pit11_odmawia_w_skladniku_skali(conn):
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=None, zakres=("zdrowotne",))

    with pytest.raises(PodatkiError) as blad:
        pit37.skladnik_skali(conn, 2026)
    assert blad.value.kod == "podatki.brak_pit11_umowa_o_prace"



def test_dezaktywacja_osoby_bez_okresow_ustawia_aktywny_zero(conn):
    """C252#2: osoba bez okresów i podstaw przestaje być aktywna (błędnie dodany profil). Drugie wywołanie to odmowa."""
    uid = ub.zapisz_ubezpieczonego(conn, imie="Anna", nazwisko="Testowa", pesel="90010100016", rola="pracownik")
    ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert conn.execute("SELECT aktywny FROM ubezpieczony WHERE id = ?", (uid,)).fetchone()[0] == 0
    with pytest.raises(NieprawidloweDaneError, match="już nieaktywna"):
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)


def test_dezaktywacja_odmawia_gdy_okres_albo_podstawa_trwa(conn):
    """Okres 05 10 bez daty końca trwa: program nie zgaduje daty końca, więc odmawia i zostawia osobę aktywną.
    Podstawa z etatu bez końca to ta sama odmowa."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=None, podstawa_er_z_etatu="4806.00")
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError, match="Najpierw"):
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert conn.execute("SELECT aktywny FROM ubezpieczony WHERE id = ?", (uid,)).fetchone()[0] == 1


def test_dezaktywacja_odmawia_przy_miesiacu_rozliczonym(conn, monkeypatch):
    """Okres zamknięty, ale za lipiec 2026 jest wpłata składek albo złożona DRA (tu podstawiona przez
    `miesiace_rozliczone`): dezaktywacja nie cofa rozliczenia, więc odmawia z miesiącem i nie zmienia osoby."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 9, 30))
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    monkeypatch.setattr(ub, "miesiace_rozliczone", lambda conn_, *, okres: ("2026-07",))
    with pytest.raises(NieprawidloweDaneError, match="rozliczony 2026-07"):
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert conn.execute("SELECT aktywny FROM ubezpieczony WHERE id = ?", (uid,)).fetchone()[0] == 1


def test_dezaktywacja_przy_otwartym_etacie_wskazuje_zamkniecie_okna_nie_okresu(conn):
    """Uwaga 9: okres zamknięty 30.06.2026, a okno podstawy z etatu bez końca. Komunikat nie każe zamykać okresu
    (`okres-zamknij` zamyka tylko okres), tylko podaje polecenie, które zamyka okno etatu."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 6, 30))
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do=None, kwota=Decimal("4806.00")
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert "podstawa-etatu-zamknij" in str(blad.value)
    assert "okres-zamknij" not in str(blad.value)
    assert conn.execute("SELECT aktywny FROM ubezpieczony WHERE id = ?", (uid,)).fetchone()[0] == 1


def test_zamkniecie_okna_etatu_otwiera_dezaktywacje(conn):
    """Okno podstawy z etatu zamknięte ostatnim miesiącem 2026-06 przestaje trwać; okres też się kończy 30.06,
    więc dezaktywacja przechodzi i osoba jest nieaktywna."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 6, 30))
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do=None, kwota=Decimal("4806.00")
    )

    przed, koniec = ub.zamknij_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_do="2026-06")
    assert przed.miesiac_do is None
    assert koniec == "2026-06"
    assert [w.miesiac_do for w in ub.lista_podstaw_etatu(conn, uid)] == ["2026-06"]

    ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert conn.execute("SELECT aktywny FROM ubezpieczony WHERE id = ?", (uid,)).fetchone()[0] == 0


def test_zamkniecie_etatu_bez_otwartego_okna_odmawia(conn):
    uid = _osoba(conn, rola="pracownik")

    with pytest.raises(NieprawidloweDaneError, match="nie ma otwartej") as blad:
        ub.zamknij_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_do="2026-06")
    assert blad.value.kod == "podatki.podstawa_etatu"


def test_zamkniecie_etatu_przed_poczatkiem_okna_odmawia(conn):
    uid = _osoba(conn, rola="pracownik")
    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00")
    )

    with pytest.raises(NieprawidloweDaneError, match="wcześniejszy"):
        ub.zamknij_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_do="2026-06")
    assert [w.miesiac_do for w in ub.lista_podstaw_etatu(conn, uid)] == [None]


def test_zamkniecie_etatu_odmawia_przy_rozliczonym_miesiacu_po_koncu_okna(conn):
    """Wpłata za sierpień 2026 wypada po końcu okna zamykanego na czerwcu: zamknięcie zmienia rozliczony miesiąc,
    więc bez `potwierdzam_korekte_dra` odmawia, nic nie zapisuje i okno zostaje otwarte."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=None)
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do=None, kwota=Decimal("4806.00")
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 10),
        okres="2026-08",
        kwota=Decimal("432.54"),
    )

    with pytest.raises(NieprawidloweDaneError, match="potwierdzenia korekty DRA") as blad:
        ub.zamknij_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_do="2026-06")
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-08" in str(blad.value)
    assert [w.miesiac_do for w in ub.lista_podstaw_etatu(conn, uid)] == [None]


def test_zamkniecie_etatu_z_potwierdzeniem_zapisuje_i_zwraca_miesiace_do_korekty(conn):
    """Z `potwierdzam_korekte_dra` zamknięcie się zapisuje. Miesiąc rozliczony po końcu okna (sierpień 2026) wraca
    z `miesiace_do_korekty_zamkniecia_etatu`, żeby komunikat i dziennik mogły go nazwać; korekty DRA program nie składa."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=None)
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do=None, kwota=Decimal("4806.00")
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 10),
        okres="2026-08",
        kwota=Decimal("432.54"),
    )
    assert ub.miesiace_do_korekty_zamkniecia_etatu(conn, ubezpieczony_id=uid, miesiac_do="2026-06") == ("2026-08",)

    przed, koniec = ub.zamknij_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_do="2026-06", potwierdzam_korekte_dra=True
    )
    assert przed.miesiac_do is None
    assert koniec == "2026-06"
    assert [w.miesiac_do for w in ub.lista_podstaw_etatu(conn, uid)] == ["2026-06"]


def _aktywny(conn, uid: int) -> int:
    return conn.execute("SELECT aktywny FROM ubezpieczony WHERE id = ?", (uid,)).fetchone()[0]


@pytest.mark.parametrize("koniec", [DZIS, date(2027, 3, 31)])
def test_dezaktywacja_odmawia_gdy_okres_konczy_sie_dzis_lub_pozniej(conn, koniec):
    """Koniec okresu w dniu `dzis` albo później to jeszcze trwanie: osoba zostaje aktywna, a komunikat podaje,
    kiedy dezaktywacja przyjdzie."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=koniec)
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError, match="trwa do końca tego dnia") as blad:
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert blad.value.kod == "podatki.ubezpieczony_okres_trwa"
    assert _aktywny(conn, uid) == 1


def test_dezaktywacja_przechodzi_gdy_okres_skonczyl_sie_dzien_wczesniej(conn):
    """Okres, który kończy się 21.12.2026 (dzień przed `DZIS`), już nie trwa."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 12, 21))
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]

    ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert _aktywny(conn, uid) == 0


def test_dezaktywacja_odmawia_gdy_okno_etatu_trwa_w_biezacym_miesiacu(conn):
    """Okno podstawy z etatu końące się w grudniu 2026 (bieżący miesiąc `DZIS`) jeszcze trwa."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 6, 30))
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do="2026-12", kwota=Decimal("4806.00")
    )

    with pytest.raises(NieprawidloweDaneError, match="do końca tego miesiąca") as blad:
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert blad.value.kod == "podatki.ubezpieczony_etat_trwa"
    assert _aktywny(conn, uid) == 1


def test_dezaktywacja_przechodzi_gdy_okno_etatu_skonczylo_sie_miesiac_wczesniej(conn):
    """Okno z etatu do listopada 2026 nie trwa w grudniu 2026, więc nie blokuje dezaktywacji."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 6, 30))
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do="2026-11", kwota=Decimal("4806.00")
    )

    ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert _aktywny(conn, uid) == 0


def test_dezaktywacja_odmawia_przy_trwajacym_okresie_wspolnika(conn):
    """Okres wspólnika bez końca trwa: wykreślenie z KRS zapisuje się poleceniem `wspolnik-zamknij`, więc odmowa
    z kodem wspólnika, a osoba zostaje aktywna."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 6, 30))
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    conn.execute(
        "INSERT INTO okres_wspolnika (ubezpieczony_id, obowiazuje_od) VALUES (?, ?)", (uid, "2026-01-01")
    )

    with pytest.raises(NieprawidloweDaneError, match="wspolnik-zamknij") as blad:
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert blad.value.kod == "podatki.ubezpieczony_wspolnik_trwa"
    assert _aktywny(conn, uid) == 1


def test_dezaktywacja_pracownika_z_trwajaca_umowa_placowa_odmawia(conn, tmp_path):
    """Uwaga 3: listy płac i DRA liczą pracownika z trwającą umówą (`place/` nie czyta `aktywny`), więc
    dezaktywacja odmawia i wskazuje zakończenie umowy. Umowę zakłada ten sam zasiew co w test_zus_kedu_platnika."""
    from tests.conftest import kontekst_testowy, oznacz_podmiot
    from tests.test_zus_kedu_platnika import PESEL_PRACOWNIK, _cfg, _umowa

    oznacz_podmiot(conn)
    _umowa(_cfg(tmp_path), conn, kontekst_testowy("dezaktywacja pracownika"))
    uid = conn.execute("SELECT id FROM ubezpieczony WHERE pesel = ?", (PESEL_PRACOWNIK,)).fetchone()[0]

    with pytest.raises(NieprawidloweDaneError, match="place umowa zakoncz") as blad:
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert blad.value.kod == "podatki.ubezpieczony_umowa_trwa"
    assert _aktywny(conn, uid) == 1


def test_dezaktywacja_pracownika_z_umowa_z_data_konca_mowi_do_kiedy_trwa(conn, tmp_path):
    """Uwaga 4: umowa z datą końca nie zamyka się już poleceniem `place umowa zakoncz`, bo ono odmawia umowy z końcem.
    Komunikat podaje więc dzień, do którego umowa trwa, i nie każe jej zamykać. Umowa do 2027-06-30 trwa dziś."""
    from tests.conftest import kontekst_testowy, oznacz_podmiot
    from tests.test_zus_kedu_platnika import PESEL_PRACOWNIK, _cfg, _umowa

    oznacz_podmiot(conn)
    _umowa(_cfg(tmp_path), conn, kontekst_testowy("dezaktywacja pracownika z końcem"), obowiazuje_do_tekst="2027-06-30")
    uid = conn.execute("SELECT id FROM ubezpieczony WHERE pesel = ?", (PESEL_PRACOWNIK,)).fetchone()[0]

    with pytest.raises(NieprawidloweDaneError, match="kończy się 2027-06-30") as blad:
        ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert blad.value.kod == "podatki.ubezpieczony_umowa_trwa"
    assert "zakoncz" not in str(blad.value)
    assert _aktywny(conn, uid) == 1


def test_dezaktywacja_pracownika_bez_umowy_zmienia_tylko_wskazanie(conn):
    """Pracownik bez trwającej umowy przechodzi, a wynik niesie osobę sprzed zmiany (jej rola decyduje o komunikacie)."""
    uid = _osoba(conn, rola="pracownik")

    przed = ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)
    assert przed.rola == "pracownik"
    assert przed.aktywny is True
    assert _aktywny(conn, uid) == 0


def test_zdublowany_pesel_nieaktywnej_osoby_wskazuje_przywrocenie(conn):
    uid = _osoba(conn, rola="pracownik")
    ub.dezaktywuj_osobe(conn, ubezpieczony_id=uid, dzis=DZIS)

    with pytest.raises(PodatkiError, match=f"osoba-przywroc --ubezpieczony {uid}") as blad:
        _osoba(conn, imie="Inny", nazwisko="Inny", pesel="12345678903")
    assert blad.value.kod == "podatki.zdublowany_pesel"
    assert len(ub.lista_ubezpieczonych(conn)) == 1


def test_przywrocenie_wraca_aktywnosc_bez_zmiany_okresow(conn):
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 6, 30), aktywny=False)
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    liczba_okresow = len(ub.okresy_osoby(conn, uid))

    przed = ub.przywroc_osobe(conn, ubezpieczony_id=uid)
    assert przed.aktywny is False
    assert _aktywny(conn, uid) == 1
    assert len(ub.okresy_osoby(conn, uid)) == liczba_okresow == 1


def test_przywrocenie_aktywnej_osoby_odmawia(conn):
    uid = _osoba(conn)

    with pytest.raises(NieprawidloweDaneError, match="już aktywna") as blad:
        ub.przywroc_osobe(conn, ubezpieczony_id=uid)
    assert blad.value.kod == "podatki.ubezpieczony_aktywny"


def test_przywrocenie_drugiego_wlasciciela_odmawia(conn):
    """Program nie wybiera między dwoma właścicielami: gdy aktywny jest już inny właściciel, przywrócenie odmawia."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=date(2026, 6, 30), aktywny=False)
    uid_a = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    ub.zapisz_ubezpieczonego(conn, imie="Ewa", nazwisko="Druga", pesel="87010112349", rola="wlasciciel")

    with pytest.raises(NieprawidloweDaneError, match="najpierw dezaktywuj tamtego") as blad:
        ub.przywroc_osobe(conn, ubezpieczony_id=uid_a)
    assert blad.value.kod == "podatki.ubezpieczony_wlasciciel_dwoch"
    assert _aktywny(conn, uid_a) == 0
