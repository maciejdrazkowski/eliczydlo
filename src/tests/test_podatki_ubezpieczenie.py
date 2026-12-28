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
from eliczydlo.place import pit11
from eliczydlo.podatki import pit37, skladki_spoleczne, wplaty
from eliczydlo.podatki import ubezpieczenie as ub
from eliczydlo.zlozenia import model as zlozenia_model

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
    with pytest.raises(PodatkiError, match="123456") as blad:
        _osoba(conn, imie="Inny", nazwisko="Inny", pesel="12345678903")
    # Ręcznie: 12345678903 to 6 cyfr jawnie i 5 kropek. `match` pasuje też do pełnego numeru, więc sprawdzam oba.
    assert "12345678903" not in str(blad.value)
    assert "123456•••••" in str(blad.value)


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
    # Start 13.01.2026: sześć pełnych miesięcy od lutego kończy się 31.07.2026 (ZUS), więc 1.08.2026 odmawia.
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    with pytest.raises(NieprawidloweDaneError, match="6 miesięcy"):
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 13),
            obowiazuje_do=date(2026, 8, 1),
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


@pytest.mark.parametrize(
    ("rodzaj", "kod", "do", "podstawa", "koniec", "przechodzi"),
    [
        ("preferencyjne_skladki", "05 70 00", None, "art. 18a ust. 1", date(2020, 12, 31), True),
        ("preferencyjne_skladki", "05 70 00", None, "art. 18a ust. 1", date(2021, 1, 1), False),
        ("ulga_na_start", "05 40 00", date(2026, 6, 30), "art. 18 ust. 1", date(2020, 12, 31), True),
        # Ulga na start liczy 60 miesięcy od dnia zakończenia (b036daeb8), więc 60 miesięcy od 1.01.2021 mija 1.01.2026
        # i ulga przechodzi. Odmowa przy tym dniu byłaby sprzeczna z tą regułą.
        ("ulga_na_start", "05 40 00", date(2026, 6, 30), "art. 18 ust. 1", date(2021, 1, 1), True),
    ],
)
def test_granica_60_miesiecy_przerwy_obu_rodzajow_ulg(tmp_path, conn, rodzaj, kod, do, podstawa, koniec, przechodzi):
    """Poprzedni okres kończy się 31.12.2020, nowy zaczyna się 1.01.2026. Okres 60 miesięcy przed startem to
    2021-01 .. 2025-12 (ręcznie: 5 lat po 12 miesiącach). Poprzedni okres nie prowadzi w żadnym z nich, więc ulga
    przechodzi. Składki preferencyjne liczą pełne miesiące: koniec 1.01.2021 to działalność prowadzona w styczniu 2021,
    czyli w jednym z tych 60 miesięcy, więc odmowa (art. 18a ust. 2 pkt 1 u.s.u.s.). Ulga na start liczy od dnia
    zakończenia, więc przy końcu 1.01.2021 przechodzi (parametry tabeli)."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2018, 1, 1), obowiazuje_do=koniec, kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), kod_tytulu=kod)
    if przechodzi:
        ulga_id = ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj=rodzaj,
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=do,
            podstawa_prawna=podstawa,
            byly_pracodawca=False,
        )
        assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]
    else:
        with pytest.raises(NieprawidloweDaneError) as blad:
            ub.zapisz_ulge(
                conn,
                okres_ubezpieczenia_id=oid,
                rodzaj=rodzaj,
                obowiazuje_od=date(2026, 1, 1),
                obowiazuje_do=do,
                podstawa_prawna=podstawa,
                byly_pracodawca=False,
            )
        assert blad.value.kod == "podatki.ulga_przerwa_60_miesiecy"
        assert ub.ulgi_okresu(conn, oid) == ()


@pytest.mark.parametrize(
    ("koniec", "przechodzi"),
    [(date(2020, 12, 31), True), (date(2021, 1, 10), False), (date(2026, 1, 14), False)],
)
def test_start_w_srodku_miesiaca_liczy_60_pelnych_miesiecy(tmp_path, conn, koniec, przechodzi):
    """Start 15.01.2026. Okres 60 miesięcy kalendarzowych przed nim to 2021-01 .. 2025-12: liczy się pełnymi
    miesiącami, bez dnia. Koniec 31.12.2020 przechodzi. Koniec 10.01.2021 to działalność w styczniu 2021, czyli w
    jednym z tych miesięcy: odmowa. Koniec 14.01.2026, dzień przed startem, to działalność prowadzona tuż przed
    rozpoczęciem: odmowa. Przed poprawką próg z dniem (15.01.2021) przepuszczał koniec 10.01.2021."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2018, 1, 1), obowiazuje_do=koniec, kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 15), kod_tytulu="05 70 00")
    wpis = dict(
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 1, 15),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )
    if przechodzi:
        ulga_id = ub.zapisz_ulge(conn, **wpis)
        assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]
    else:
        with pytest.raises(NieprawidloweDaneError) as blad:
            ub.zapisz_ulge(conn, **wpis)
        assert blad.value.kod == "podatki.ulga_przerwa_60_miesiecy"
        assert ub.ulgi_okresu(conn, oid) == ()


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


# --- ciągła działalność: 60 miesięcy, ulga na start od w trakcie miesiąca, limity łączne ---


def test_preferencje_po_ulgach_na_start_tej_samej_dzialalnosci_przechodza(tmp_path, conn):
    """05 40 od 1.01.2026 do 30.06.2026, potem 05 70 od 1.07.2026: to jedna działalność, więc 60 miesięcy
    liczy się przed 1.01.2026 (art. 18a ust. 2 pkt 1 u.s.u.s.), a nie przed 1.07.2026. Przed poprawką
    poprzedni okres 05 40 blokował tę ulgę jako „przerwa 60 miesięcy"; ulga od 1.07.2026 nie ma wtedy wpisu."""
    uid = _osoba(conn)
    oid_start = _okres(
        conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), kod_tytulu="05 40 00"
    )
    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid_start,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 6, 30),
        podstawa_prawna="art. 18 ust. 1",
        byly_pracodawca=False,
    )
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 7, 1), kod_tytulu="05 70 00")

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )
    assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]


def test_ulga_na_start_od_w_trakcie_miesiaca_konczy_sie_31_lipca(tmp_path, conn):
    """Start 13.01.2026: ulga liczy się od lutego, sześć pełnych miesięcy to luty-lipiec, koniec 31.07.2026
    (ZUS, „Ulga na start, preferencyjna podstawa”: „okres ulgi liczysz od kolejnego miesiąca").
    Stara reguła (start + 6 miesięcy - 1 dzień) kończyła ją 12.07.2026 i odmawiała 31.07.2026."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 13), kod_tytulu="05 40 00")

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 1, 13),
        obowiazuje_do=date(2026, 7, 31),
        podstawa_prawna="art. 18 ust. 1",
        byly_pracodawca=False,
    )
    assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]


def test_ulga_na_start_od_w_trakcie_miesiaca_odmawia_po_31_lipca(tmp_path, conn):
    """Start 13.01.2026: granica to 31.07.2026, więc koniec 1.08.2026 odmawia (sześć miesięcy od lutego)."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 13), kod_tytulu="05 40 00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 13),
            obowiazuje_do=date(2026, 8, 1),
            podstawa_prawna="art. 18 ust. 1",
            byly_pracodawca=False,
        )
    assert blad.value.kod == "podatki.ulga_przekracza_limit"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_druga_ulga_na_start_w_tej_samej_dzialalnosci_przekracza_limit(tmp_path, conn):
    """Pierwsza ulga 1.01.2026-30.06.2026 zajmuje 6 miesięcy (sty-cze). Druga 1.07.2026-31.12.2026 to
    kolejne 6 (lip-gru), razem 12 > 6: odmowa. Przed poprawką obie były przyjmowane."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), kod_tytulu="05 40 00")
    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 6, 30),
        podstawa_prawna="art. 18 ust. 1",
        byly_pracodawca=False,
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 7, 1),
            obowiazuje_do=date(2026, 12, 31),
            podstawa_prawna="art. 18 ust. 1",
            byly_pracodawca=False,
        )
    assert blad.value.kod == "podatki.ulga_przekracza_limit"
    assert len(ub.ulgi_okresu(conn, oid)) == 1


def test_druga_preferencja_w_tej_samej_dzialalnosci_przekracza_24_miesiace(tmp_path, conn):
    """Pierwsza preferencja 1.01.2026-31.12.2026 to 12 miesięcy, druga 1.01.2028-31.12.2029 to 24.
    Razem 36 > 24: odmowa. Przed poprawką druga zaczynała licznik od nowa (skladki_spoleczne liczy od
    najwcześniejszej ulgi nakładającej się na miesiąc)."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), kod_tytulu="05 70 00")
    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="preferencyjne_skladki",
            obowiazuje_od=date(2028, 1, 1),
            obowiazuje_do=date(2029, 12, 31),
            podstawa_prawna="art. 18a ust. 1",
            byly_pracodawca=False,
        )
    assert blad.value.kod == "podatki.preferencja_24_miesiace"
    assert len(ub.ulgi_okresu(conn, oid)) == 1


def test_preferencja_od_15_dnia_zapisuje_sie_do_konca_24_pelnych_miesiecy(tmp_path, conn):
    """Zapis ulgi liczy 24 miesiące tak jak `skladki_spoleczne`: od pierwszego pełnego. Od 15.01.2026 to
    luty 2026 - styczeń 2028, więc koniec 31.01.2028 przechodzi, mimo że ze styczniem 2026 byłoby ich 25."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 15), kod_tytulu="05 70 00")

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 1, 15),
        obowiazuje_do=date(2028, 1, 31),
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )

    assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]


@pytest.mark.parametrize("kod_poprzedni", ["05 10 00", "05 90 00"])
@pytest.mark.parametrize(
    ("rodzaj", "kod", "do", "podstawa"),
    [
        ("preferencyjne_skladki", "05 70 00", None, "art. 18a ust. 1"),
        ("ulga_na_start", "05 40 00", date(2026, 6, 30), "art. 18 ust. 1"),
    ],
)
def test_przylegajaca_dzialalnosc_prowadzona_przerywa_ciaglosc_ulgi(
    tmp_path, conn, kod_poprzedni, rodzaj, kod, do, podstawa
):
    """05 10 od 1.01.2023 do 31.12.2025, potem 05 70 (albo 05 40) od 1.01.2026: to nie jedna działalność. Okres 05 10 (albo
    Mały ZUS Plus 05 90) to działalność prowadzona, więc 60 miesięcy liczy się od niego i ulga przepada (art. 18a
    ust. 2 pkt 1 u.s.u.s.). Przed poprawką łańcuch przechodził przez przylegający okres i kontrolę pomijał."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2023, 1, 1), obowiazuje_do=date(2025, 12, 31), kod_tytulu=kod_poprzedni)
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), kod_tytulu=kod)

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj=rodzaj,
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=do,
            podstawa_prawna=podstawa,
            byly_pracodawca=False,
        )
    assert blad.value.kod == "podatki.ulga_przerwa_60_miesiecy"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_zmiana_kodu_05_70_na_05_72_w_tej_samej_uldze_nie_odmawia(tmp_path, conn):
    """05 70 od 1.01.2026 do 30.06.2026 z ulgą 1.01-30.06, potem 05 72 od 1.07.2026 z ulgą od 1.01.2026 (ciągłość,
    jak przy zapisie ulgi z datą początku pierwotnej). Ulga od stycznia 2026 bez końca zajmuje 24 kolejne miesiące,
    sty 2026 - gru 2027, czyli dokładnie limit; czas z 05 70 (sty-cze) mieści się w nim. Zmiana kodu w ciągłej
    działalności nie odmawia."""
    uid = _osoba(conn)
    oid_70 = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), kod_tytulu="05 70 00")
    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid_70,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 6, 30),
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 7, 1), kod_tytulu="05 72 00")

    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )
    assert len(ub.ulgi_okresu(conn, oid)) == 1


def test_druga_preferencja_na_kolejnym_okresie_wychodzi_poza_okno_24_miesiecy(tmp_path, conn):
    """05 70 od 1.01.2026 do 31.12.2027 z ulgą 2026 (12 miesięcy), potem 05 70 od 1.01.2028 z ulgą 2028 (12 miesięcy).
    Razem 24 miesiące, ale 24 miesiące kalendarzowe liczą się od pierwszej ulgi tej działalności (art. 18a ust. 1
    u.s.u.s.), więc 2028 to miesiąc 25 i odmowa. Przed poprawką sama suma miesięcy przepuszczała."""
    uid = _osoba(conn)
    pierwszy = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2027, 12, 31), kod_tytulu="05 70 00")
    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=pierwszy,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )
    oid = _okres(conn, uid, obowiazuje_od=date(2028, 1, 1), kod_tytulu="05 70 00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="preferencyjne_skladki",
            obowiazuje_od=date(2028, 1, 1),
            obowiazuje_do=date(2028, 12, 31),
            podstawa_prawna="art. 18a ust. 1",
            byly_pracodawca=False,
        )
    assert blad.value.kod == "podatki.preferencja_24_miesiace"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_05_70_05_10_i_05_70_po_2028_odmawia_z_powodu_60_miesiecy(tmp_path, conn):
    """Scenariusz z uwagi 3.2: 05 70 z ulgą w 2026, 05 10 w 2027-2028, 05 70 z ulgą od 1.01.2029. Działalność
    prowadzona w 2027-2028 leży w 60 miesiącach przed startem 2029 (art. 18a ust. 2 pkt 1 u.s.u.s.): odmowa.
    Przed poprawką zapis przechodził, bo łańcuch przechodził przez 05 10, a składki za 2029 wychodziły zaniżone."""
    uid = _osoba(conn)
    oid_2026 = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 12, 31), kod_tytulu="05 70 00")
    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid_2026,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
    )
    _okres(conn, uid, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=date(2028, 12, 31), kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2029, 1, 1), kod_tytulu="05 70 00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="preferencyjne_skladki",
            obowiazuje_od=date(2029, 1, 1),
            obowiazuje_do=date(2029, 12, 31),
            podstawa_prawna="art. 18a ust. 1",
            byly_pracodawca=False,
        )
    assert blad.value.kod == "podatki.ulga_przerwa_60_miesiecy"
    assert ub.ulgi_okresu(conn, oid) == ()


@pytest.mark.parametrize(
    ("do", "przechodzi"),
    [(date(2027, 12, 31), True), (date(2028, 1, 31), False)],
)
def test_preferencje_po_05_10_licza_24_miesiace_od_rozpoczecia_dzialalnosci(tmp_path, conn, do, przechodzi):
    """05 10 od 1.01.2026 do 30.06.2026, potem 05 70 od 1.07.2026: to jedna działalność od 1.01.2026. Licznik 24
    miesięcy idzie od tego dnia (miesiąc 1 to sty 2026, miesiąc 24 to gru 2027): ulga do 31.12.2027 przechodzi, do
    31.01.2028 odmawia limitem (sty 2028 to miesiąc 25). Przed poprawką okres 05 10 był odmową 60 miesięcy."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 7, 1), kod_tytulu="05 70 00")
    wpis = dict(
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=do,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
        data_rozpoczecia=date(2026, 1, 1),
    )
    if przechodzi:
        ub.zapisz_ulge(conn, **wpis)
        ulga = ub.ulgi_okresu(conn, oid)[0]
        assert ulga.liczona_od == date(2026, 1, 1)
        assert ulga.poczatek_liczenia == date(2026, 1, 1)
    else:
        with pytest.raises(NieprawidloweDaneError) as blad:
            ub.zapisz_ulge(conn, **wpis)
        assert blad.value.kod == "podatki.preferencja_24_miesiace"
        assert ub.ulgi_okresu(conn, oid) == ()


def test_preferencje_po_05_10_dluzej_niz_24_miesiace_odmawiaja_limitem(tmp_path, conn):
    """05 10 od 1.01.2026 do 31.12.2028, potem 05 70 od 1.01.2029. Licznik idzie od 1.01.2026, więc 2029 to już po 24
    miesiącach: odmowa limitem, a nie z powodu przerwy."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2028, 12, 31), kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2029, 1, 1), kod_tytulu="05 70 00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="preferencyjne_skladki",
            obowiazuje_od=date(2029, 1, 1),
            obowiazuje_do=None,
            podstawa_prawna="art. 18a ust. 1",
            byly_pracodawca=False,
            data_rozpoczecia=date(2026, 1, 1),
        )
    assert blad.value.kod == "podatki.preferencja_24_miesiace"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_ulga_na_start_po_05_10_tej_samej_dzialalnosci_odmawia(tmp_path, conn):
    """05 10 od 1.01.2026 do 30.06.2026, potem 05 40 z ulgą na start od 1.07.2026: to ta sama działalność, a ulga
    przysługuje tylko na jej początku (art. 18 ust. 1 ustawy Prawo przedsiębiorców). Z datą rozpoczęcia kod
    `ulga_po_dzialalnosci`. Bez daty program nie wie, czy to ta sama działalność, więc odmawia jak dotąd, z dopiskiem."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 7, 1), obowiazuje_do=date(2026, 12, 31), kod_tytulu="05 40 00")
    wpis = dict(
        okres_ubezpieczenia_id=oid,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=date(2026, 12, 31),
        podstawa_prawna="art. 18 ust. 1",
        byly_pracodawca=False,
    )

    with pytest.raises(NieprawidloweDaneError) as z_data:
        ub.zapisz_ulge(conn, **wpis, data_rozpoczecia=date(2026, 1, 1))
    assert z_data.value.kod == "podatki.ulga_po_dzialalnosci"

    with pytest.raises(NieprawidloweDaneError) as bez_daty:
        ub.zapisz_ulge(conn, **wpis)
    assert bez_daty.value.kod == "podatki.ulga_przerwa_60_miesiecy"
    assert "daty rozpoczęcia działalności" in str(bez_daty.value)
    assert ub.ulgi_okresu(conn, oid) == ()


def test_preferencje_po_uldze_na_start_nie_maja_liczona_od(tmp_path, conn):
    """Ulga na start 05 40 od 1.01.2026 (6 miesięcy), potem 05 70 od 1.07.2026. Licznik składek preferencyjnych idzie
    od własnego początku, a nie od rozpoczęcia działalności (art. 18aa ust. 1 i 3 u.s.u.s.), więc `liczona_od` zostaje puste."""
    uid = _osoba(conn)
    oid_start = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), kod_tytulu="05 40 00")
    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid_start,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 6, 30),
        podstawa_prawna="art. 18 ust. 1",
        byly_pracodawca=False,
        data_rozpoczecia=date(2026, 1, 1),
    )
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 7, 1), kod_tytulu="05 70 00")
    ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        byly_pracodawca=False,
        data_rozpoczecia=date(2026, 1, 1),
    )
    ulga = ub.ulgi_okresu(conn, oid)[0]
    assert ulga.liczona_od is None
    assert ulga.poczatek_liczenia == date(2026, 7, 1)


def test_preferencje_po_dzialalnosci_sprzed_rozpoczecia_odmawiaja_60_miesiecy(tmp_path, conn):
    """Poprzednia działalność (05 10) skończyła się 31.12.2025, a nowa zaczyna się 1.01.2026: to inna działalność,
    więc 60 miesięcy liczy się jak dotąd i odmowa zostaje."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2019, 1, 1), obowiazuje_do=date(2025, 12, 31), kod_tytulu="05 10 00")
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
            data_rozpoczecia=date(2026, 1, 1),
        )
    assert blad.value.kod == "podatki.ulga_przerwa_60_miesiecy"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_granica_60_miesiecy_ulga_na_start_liczy_od_dnia(tmp_path, conn):
    """05 10 od 1.01.2019 do 10.01.2021, nowy start 15.01.2026 z ulgą na start do 31.07.2026. Od dnia 10.01.2021
    upłynęło 60 miesięcy przed 15.01.2026 (od 10.01.2026), więc ulga przechodzi. Przed poprawką liczenie pełnymi
    miesiącami od 1.01.2021 odmawiało, bo 10.01.2021 wpadał w te 60 miesięcy."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2019, 1, 1), obowiazuje_do=date(2021, 1, 10), kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 15), kod_tytulu="05 40 00")

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 1, 15),
        obowiazuje_do=date(2026, 7, 31),
        podstawa_prawna="art. 18 ust. 1",
        byly_pracodawca=False,
    )

    assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]


def test_granica_60_miesiecy_preferencje_nadal_pelne_miesiace(tmp_path, conn):
    """Ten sam okres 05 10 do 10.01.2021 i start 15.01.2026, ale składki preferencyjne (05 70). Ich 60 miesięcy to
    pełne miesiące kalendarzowe od 1.01.2021 (art. 18a ust. 2 pkt 1 u.s.u.s.), więc 10.01.2021 wpada w okres: odmowa."""
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2019, 1, 1), obowiazuje_do=date(2021, 1, 10), kod_tytulu="05 10 00")
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 15), kod_tytulu="05 70 00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="preferencyjne_skladki",
            obowiazuje_od=date(2026, 1, 15),
            obowiazuje_do=None,
            podstawa_prawna="art. 18a ust. 1",
            byly_pracodawca=False,
        )
    assert blad.value.kod == "podatki.ulga_przerwa_60_miesiecy"
    assert ub.ulgi_okresu(conn, oid) == ()



def test_wakacje_odmawiaja_przy_okresie_bez_pelnych_skladek(tmp_path, conn):
    """Okres 05 10 00 tylko ze zdrowotną i bez podstawy: wakacje za lipiec 2026 odmawiają przed zapisem ulgi.
    Ręcznie: 1.07.2026 do 31.07.2026 to pełny miesiąc (lipiec ma 31 dni), więc format wakacji przechodzi
    i odmowa wynika wyłącznie z braku składek emerytalnej i podstawy."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, kod_tytulu="05 10 00", zakres_skladek=("zdrowotne",))
    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="wakacje_skladkowe",
            obowiazuje_od=date(2026, 7, 1),
            obowiazuje_do=date(2026, 7, 31),
            podstawa_prawna="art. 17a ustawy o systemie ubezpieczeń społecznych",
        )
    assert blad.value.kod == "podatki.ulga"
    assert ub.ulgi_okresu(conn, oid) == ()


def test_odmowa_wakacji_wskazuje_usuniecie_okresu_a_nie_ulgi(tmp_path, conn):
    """Uwaga z recenzji 17: przy okresie bez pełnych składek odmowa wakacji mówi o `okres-usun`. Nie ma tu ulgi do
    usunięcia (wakacje się nie zapisały), więc wskazanie `ulga-usun` byłoby mylące. Ten sam przypadek co wyżej,
    sprawdzony treścią komunikatu: w tekście jest `okres-usun`, nie ma `ulga-usun`."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, kod_tytulu="05 10 00", zakres_skladek=("zdrowotne",))
    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="wakacje_skladkowe",
            obowiazuje_od=date(2026, 7, 1),
            obowiazuje_do=date(2026, 7, 31),
            podstawa_prawna="art. 17a ustawy o systemie ubezpieczeń społecznych",
        )
    assert "okres-usun" in str(blad.value)
    assert "ulga-usun" not in str(blad.value)


def test_wakacje_odmawiaja_przy_05_70_z_podstawa_bez_emerytalnej(tmp_path, conn):
    """Okres 05 70 00 z zapisaną podstawą 5652,00 i zakresem tylko zdrowotnym. Dla kodu preferencyjnego
    liczy się zakres z emerytalną, więc sama podstawa nie wystarcza: odmowa `podatki.ulga`, bez wiersza."""
    uid = _osoba(conn)
    oid = _okres(
        conn, uid, kod_tytulu="05 70 00", zakres_skladek=("zdrowotne",), podstawa_deklarowana="5652,00"
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="wakacje_skladkowe",
            obowiazuje_od=date(2026, 7, 1),
            obowiazuje_do=date(2026, 7, 31),
            podstawa_prawna="art. 17a ustawy o systemie ubezpieczeń społecznych",
        )
    assert blad.value.kod == "podatki.ulga"
    assert ub.ulgi_okresu(conn, oid) == ()


@pytest.mark.parametrize(
    ("kod", "zakres", "podstawa"),
    [
        ("05 10 00", ("zdrowotne", "emerytalne", "rentowe"), None),
        ("05 10 00", ("zdrowotne",), "5652,00"),
    ],
)
def test_wakacje_przechodza_przy_pelnych_skladkach(tmp_path, conn, kod, zakres, podstawa):
    """Pełny ZUS zapisuje wakacje: albo zakres z emerytalną, albo zapisana podstawa dla kodu 05 10 (reguła `pelny`
    z `_wakacje_pelny`). Ręcznie: lipiec 2026 to 31 dni, zapis 1.07–31.07, więc zakres jest pełnym miesiącem."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, kod_tytulu=kod, zakres_skladek=zakres, podstawa_deklarowana=podstawa)
    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="wakacje_skladkowe",
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=date(2026, 7, 31),
        podstawa_prawna="art. 17a ustawy o systemie ubezpieczeń społecznych",
    )
    assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]


def test_wakacje_przy_nieistniejacym_okresie_zachowuja_kod_ulga(tmp_path, conn):
    """Okres, którego nie ma, dalej odmawia kodem `podatki.ulga` (nie `podatki.okres_ubezpieczenia`)."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=999999,
            rodzaj="wakacje_skladkowe",
            obowiazuje_od=date(2026, 7, 1),
            obowiazuje_do=date(2026, 7, 31),
            podstawa_prawna="art. 17a ustawy o systemie ubezpieczeń społecznych",
        )
    assert blad.value.kod == "podatki.ulga"


def test_podstawa_etatu_za_zlozona_dra_wymaga_potwierdzenia(tmp_path, conn):
    """Właściciel z okresem od 1.01.2026 bez końca i złożoną DRA za marzec 2027. Podstawa z etatu od 2027-03 bez
    końca zmienia składkę za ten miesiąc, więc bez potwierdzenia odmawia i nie zapisuje wiersza. Z potwierdzeniem
    zapisuje jeden wiersz. Ręcznie: 2027-03 należy do okna od 2027-03 bez końca, więc DRA za ten miesiąc jest objęta."""
    _wlasciciel_z_okresem(conn, od=date(2026, 1, 1), do=None)
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    zlozenia_model.zapisz(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2027-03", zlozono="2027-04-20 10:00"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_podstawe_etatu(
            conn, ubezpieczony_id=uid, miesiac_od="2027-03", miesiac_do=None, kwota=Decimal("4806.00")
        )
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2027-03" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM podstawa_etatu").fetchone()[0] == 0

    ub.zapisz_podstawe_etatu(
        conn,
        ubezpieczony_id=uid,
        miesiac_od="2027-03",
        miesiac_do=None,
        kwota=Decimal("4806.00"),
        potwierdzam_korekte_dra=True,
    )
    assert conn.execute("SELECT COUNT(*) FROM podstawa_etatu").fetchone()[0] == 1


def test_ulga_wakacje_za_zlozona_dra_wymaga_potwierdzenia(tmp_path, conn):
    """Okres 05 10 z pełnymi składkami od 1.01.2026 bez końca i złożona DRA za marzec 2027. Wakacje składkowe za
    marzec 2027 zmieniają składkę tego miesiąca, więc bez potwierdzenia odmawia i nie trafia do ulga_skladkowa.
    Z potwierdzeniem zapisuje się jeden wiersz. Ręcznie: 1.03.2027 do 31.03.2027 to pełny marzec (31 dni)."""
    _wlasciciel_z_okresem(
        conn, od=date(2026, 1, 1), do=None, zakres=("zdrowotne", "emerytalne", "rentowe")
    )
    oid = conn.execute("SELECT id FROM okres_ubezpieczenia").fetchone()[0]
    zlozenia_model.zapisz(
        conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2027-03", zlozono="2027-04-20 10:00"
    )
    wpis = dict(
        okres_ubezpieczenia_id=oid,
        rodzaj="wakacje_skladkowe",
        obowiazuje_od=date(2027, 3, 1),
        obowiazuje_do=date(2027, 3, 31),
        podstawa_prawna="art. 17a ustawy o systemie ubezpieczeń społecznych",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_ulge(conn, **wpis)
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert ub.ulgi_okresu(conn, oid) == ()

    ulga_id = ub.zapisz_ulge(conn, **wpis, potwierdzam_korekte_dra=True)
    assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]


def test_nowe_okno_podstawy_zamykajace_stare_odmawia_przy_rozliczonym_miesiacu(tmp_path, conn):
    """Okno otwarte od 2025-01 (bez podstawy wpisanej osobno), wpłata za sierpień 2026, nowe okno 2026-01 do 2026-03
    bez potwierdzenia. Nowe okno zamyka stare na 2025-12, więc miesiące od 2026-01 zmieniają się: w tym sierpień 2026
    z wpłatą. Odmowa, a stare okno zostaje bez końca. Ręcznie: sierpień 2026 wypada w zakresie od 2026-01 do końca."""
    _wlasciciel_z_okresem(conn, od=date(2025, 1, 1), do=None, podstawa_er_z_etatu="4806.00")
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 9, 10),
        okres="2026-08",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.zapisz_podstawe_etatu(
            conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do="2026-03", kwota=Decimal("5000.00")
        )
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-08" in str(blad.value)
    okna = ub.lista_podstaw_etatu(conn, uid)
    assert [(w.miesiac_od, w.miesiac_do) for w in okna] == [("2025-01", None)]


def test_nowe_okno_zamkniete_przed_rozliczonym_miesiacem_przechodzi(tmp_path, conn):
    """Bez otwartego okna, wpłata za sierpień 2026, nowe okno 2026-01 do 2026-03 bez potwierdzenia. Sierpień leży
    poza nowym oknem i nic go nie zmienia, więc zapis przechodzi. Ręcznie: 2026-08 > 2026-03, zakres nie obejmuje."""
    _wlasciciel_z_okresem(conn, od=date(2025, 1, 1), do=None)
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 9, 10),
        okres="2026-08",
        kwota=Decimal("1000.00"),
    )

    ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do="2026-03", kwota=Decimal("4806.00")
    )
    okna = ub.lista_podstaw_etatu(conn, uid)
    assert [(w.miesiac_od, w.miesiac_do) for w in okna] == [("2026-01", "2026-03")]


def test_drugi_aktywny_wlasciciel_odmawia_a_osoba_wspolpracujaca_przechodzi(tmp_path, conn):
    """Pierwszy właściciel (12345678903) jest aktywny. Drugi właściciel (87010112349) dostaje odmowę
    `podatki.ubezpieczony_wlasciciel_dwoch` i nic nie trafia do kartoteki. Osoba współpracująca (90010100016) przechodzi.
    Cyfry kontrolne sprawdzone ręcznie: 87010112349 i 90010100016 to numery z poprawną sumą, jak w innych testach."""
    _osoba(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _osoba(conn, pesel="87010112349", imie="Anna", nazwisko="Testowa")
    assert blad.value.kod == "podatki.ubezpieczony_wlasciciel_dwoch"
    assert len(ub.lista_ubezpieczonych(conn)) == 1

    _osoba(conn, pesel="90010100016", rola="osoba_wspolpracujaca", imie="Ewa", nazwisko="Testowa")
    assert sorted(u.rola for u in ub.lista_ubezpieczonych(conn)) == ["osoba_wspolpracujaca", "wlasciciel"]


def test_nieaktywny_wlasciciel_nie_blokuje_nowego_wlasciciela(tmp_path, conn):
    """Poprzedni właściciel jest dezaktywowany (`aktywny = 0`), więc nowy właściciel przechodzi. Sprawdza, że odmowa
    dotyczy tylko aktywnej osoby w tej roli."""
    uid = _osoba(conn)
    conn.execute("UPDATE ubezpieczony SET aktywny = 0 WHERE id = ?", (uid,))
    _osoba(conn, pesel="87010112349", imie="Anna", nazwisko="Testowa")
    assert [u.rola for u in ub.lista_ubezpieczonych(conn, tylko_aktywni=True)] == ["wlasciciel"]


def test_usun_okres_pozwala_wpisac_poprawny_okres_na_te_same_dni(tmp_path, conn):
    """Okres 05 10 od 1.03.2026 wpisany z błędnym kodem. Wyzwalacz zakresów nie dopuszcza drugiego okresu na te same
    dni, więc usunięcie pierwszego musi go zwolnić. Po usunięciu okres 05 70 od 1.03.2026 przechodzi i w kartotece
    zostaje jeden okres. Ręcznie: okres od 1.03.2026 bez końca nakłada się z każdym innym od tej daty."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, kod_tytulu="05 10 00", obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)

    przed = ub.usun_okres(conn, okres_id=oid)
    assert przed.kod_tytulu == "051000"
    _okres(conn, uid, kod_tytulu="05 70 00", obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    assert [o.kod_tytulu for o in ub.okresy_osoby(conn, uid)] == ["057000"]
    assert conn.execute("SELECT COUNT(*) FROM zakres_skladek_okresu WHERE okres_ubezpieczenia_id = ?", (oid,)).fetchone()[0] == 0


def test_usun_okres_z_ulga_odmawia_bez_zmian(tmp_path, conn):
    """Okres 05 10 z pełnymi składkami od 1.03.2026 i wakacje za marzec 2026. Usunięcie okresu zostawiłoby ulgę bez
    okresu, więc odmowa `podatki.okres_ma_ulgi`. Okres i ulga zostają. Ręcznie: 1.03.2026 do 31.03.2026 to pełny marzec."""
    uid = _osoba(conn)
    oid = _okres(
        conn, uid, kod_tytulu="05 10 00", obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None,
        zakres_skladek=("zdrowotne", "emerytalne", "rentowe"),
    )
    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="wakacje_skladkowe",
        obowiazuje_od=date(2026, 3, 1),
        obowiazuje_do=date(2026, 3, 31),
        podstawa_prawna="art. 17a ustawy o systemie ubezpieczeń społecznych",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.usun_okres(conn, okres_id=oid)
    assert blad.value.kod == "podatki.okres_ma_ulgi"
    assert [u.id for u in ub.ulgi_okresu(conn, oid)] == [ulga_id]
    assert [o.id for o in ub.okresy_osoby(conn, uid)] == [oid]


def test_usun_okres_z_rozliczonym_miesiacem_wymaga_potwierdzenia(tmp_path, conn):
    """Okres 05 10 od 1.03.2026 z wpłatą składek za marzec 2026. Usunięcie zmienia rozliczony miesiąc, więc bez
    potwierdzenia odmawia i okres zostaje. Z potwierdzeniem okres i jego zakres składek znikają w jednej transakcji."""
    uid = _osoba(conn)
    oid = _okres(conn, uid, kod_tytulu="05 10 00", obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 4, 10),
        okres="2026-03",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.usun_okres(conn, okres_id=oid)
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-03" in str(blad.value)
    assert [o.id for o in ub.okresy_osoby(conn, uid)] == [oid]

    ub.usun_okres(conn, okres_id=oid, potwierdzam_korekte_dra=True)
    assert ub.okresy_osoby(conn, uid) == ()
    assert conn.execute("SELECT COUNT(*) FROM zakres_skladek_okresu").fetchone()[0] == 0


def test_popraw_osobe_zmienia_imie_i_nazwisko_bez_zmiany_okresow(tmp_path, conn):
    """Osoba z okresem 05 10 00 od 1.01.2026 i wpłatą za styczeń 2026. Poprawka imienia i nazwiska nie zmienia
    składek ani okresu, więc przechodzi bez potwierdzenia korekty DRA. PESEL zostaje ten sam."""
    uid = _osoba(conn, imie="Jna", nazwisko="Testowa")
    _okres(conn, uid, kod_tytulu="05 10 00", obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )

    przed = ub.popraw_osobe(conn, ubezpieczony_id=uid, imie="Jan", nazwisko="Testowy")
    assert (przed.imie, przed.nazwisko) == ("Jna", "Testowa")
    osoba = next(o for o in ub.lista_ubezpieczonych(conn) if o.id == uid)
    assert (osoba.imie, osoba.nazwisko, osoba.pesel) == ("Jan", "Testowy", "12345678903")
    assert [o.kod_tytulu for o in ub.okresy_osoby(conn, uid)] == ["051000"]


def test_popraw_osobe_odmawia_pustego_imienia_i_nie_zmienia_danych(tmp_path, conn):
    """Puste imię po obcięciu spacji odmawia, a osoba zostaje z dotychczasowymi danymi."""
    uid = _osoba(conn, imie="Jan", nazwisko="Testowy")
    with pytest.raises(NieprawidloweDaneError):
        ub.popraw_osobe(conn, ubezpieczony_id=uid, imie="   ", nazwisko="Testowy")
    osoba = next(o for o in ub.lista_ubezpieczonych(conn) if o.id == uid)
    assert (osoba.imie, osoba.nazwisko) == ("Jan", "Testowy")


def test_popraw_podstawe_etatu_za_rozliczony_miesiac_wymaga_potwierdzenia(tmp_path, conn):
    """Okno podstawy z etatu od 2026-01 z kwotą 4950,00 zł; wpłata składek za styczeń 2026 rozlicza miesiąc.
    Poprawka kwoty na 5000,00 zł zmienia rozliczony miesiąc, więc bez potwierdzenia odmawia i kwota zostaje 4950,00 zł.
    Z potwierdzeniem kwota idzie na 5000,00 zł. Rachunku składek nie ma: kwota okna nie wchodzi do wpłaty."""
    uid = _osoba(conn)
    wynik = ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do=None, kwota=Decimal("4950.00")
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.popraw_podstawe_etatu(conn, okno_id=wynik.id, miesiac_od="2026-01", miesiac_do=None, kwota=Decimal("5000.00"))
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert [w.kwota for w in ub.lista_podstaw_etatu(conn, uid)] == [Decimal("4950.00")]

    ub.popraw_podstawe_etatu(
        conn, okno_id=wynik.id, miesiac_od="2026-01", miesiac_do=None,
        kwota=Decimal("5000.00"), potwierdzam_korekte_dra=True,
    )
    assert [w.kwota for w in ub.lista_podstaw_etatu(conn, uid)] == [Decimal("5000.00")]


def test_usun_podstawe_etatu_bez_rozliczonych_miesiecy_przechodzi(tmp_path, conn):
    """Okno podstawy z etatu od 2026-07 bez wpłat i DRA: usunięcie przechodzi bez potwierdzenia i nic nie zostaje."""
    uid = _osoba(conn)
    wynik = ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4950.00")
    )

    ub.usun_podstawe_etatu(conn, okno_id=wynik.id)
    assert ub.lista_podstaw_etatu(conn, uid) == ()


def test_usun_podstawe_etatu_za_rozliczony_miesiac_wymaga_potwierdzenia(tmp_path, conn):
    """Okno od 2026-01 z wpłatą za styczeń 2026: usunięcie zmienia rozliczony miesiąc. Bez potwierdzenia odmawia, okno
    zostaje; z potwierdzeniem znika."""
    uid = _osoba(conn)
    wynik = ub.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-01", miesiac_do=None, kwota=Decimal("4950.00")
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ub.usun_podstawe_etatu(conn, okno_id=wynik.id)
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert len(ub.lista_podstaw_etatu(conn, uid)) == 1

    ub.usun_podstawe_etatu(conn, okno_id=wynik.id, potwierdzam_korekte_dra=True)
    assert ub.lista_podstaw_etatu(conn, uid) == ()


def test_popraw_podstawe_etatu_przesuwa_miesiac_bez_kolizji_z_samym_soba(tmp_path, conn):
    """Okno od 2026-02 do 2026-12. Poprawa początku na 2026-01 (o jeden miesiąc wcześniej) przechodzi, bo
    poprawiane okno nie liczy się jako kolizja. Poprzednie okno na 2025-01..2025-12 nie nachodzi.
    Rachunek: 2026-01..2026-12 i 2025-01..2025-12 nie mają wspólnego miesiąca, więc nie ma kolizji."""
    uid = _osoba(conn)
    _okres(conn, uid, kod_tytulu="05 11 00", obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)
    ub.zapisz_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_od="2025-01", miesiac_do="2025-12", kwota=Decimal("4000.00"))
    wynik = ub.zapisz_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_od="2026-02", miesiac_do="2026-12", kwota=Decimal("4500.00"))

    zmiana = ub.popraw_podstawe_etatu(
        conn, okno_id=wynik.id, miesiac_od="2026-01", miesiac_do="2026-12", kwota=Decimal("4500.00")
    )

    okno = next(w for w in ub.lista_podstaw_etatu(conn, uid) if w.id == wynik.id)
    assert (okno.miesiac_od, okno.miesiac_do, okno.kwota) == ("2026-01", "2026-12", Decimal("4500.00"))
    assert zmiana.przed != zmiana.po


def test_popraw_podstawe_etatu_odmawia_nakladania_na_inne_okno(tmp_path, conn):
    """Okno od 2026-02 i okno od 2025-01 do 2025-12. Próba przesunięcia poprawianego okna na 2025-12..2026-12
    nachodzi na okno 2025 w 2025-12, więc odmowa `podatki.nakladanie_podstaw_etatu`. Okno zostaje bez zmian."""
    uid = _osoba(conn)
    ub.zapisz_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_od="2025-01", miesiac_do="2025-12", kwota=Decimal("4000.00"))
    wynik = ub.zapisz_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_od="2026-02", miesiac_do="2026-12", kwota=Decimal("4500.00"))

    with pytest.raises(PodatkiError) as blad:
        ub.popraw_podstawe_etatu(conn, okno_id=wynik.id, miesiac_od="2025-12", miesiac_do="2026-12", kwota=Decimal("4500.00"))
    assert blad.value.kod == "podatki.nakladanie_podstaw_etatu"
    okno = next(w for w in ub.lista_podstaw_etatu(conn, uid) if w.id == wynik.id)
    assert (okno.miesiac_od, okno.miesiac_do) == ("2026-02", "2026-12")


def test_popraw_podstawe_etatu_bez_zmiany_nie_wymaga_potwierdzenia(tmp_path, conn):
    """Ta sama kwota i te same miesiące za rozliczony okres (wpłata za lipiec 2026): nic się nie zmienia, więc
    bez potwierdzenia i bez miesięcy do korekty DRA przechodzi (uwaga z recenzji)."""
    uid = _osoba(conn)
    wynik = ub.zapisz_podstawe_etatu(conn, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00"))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 8, 10),
        okres="2026-07",
        kwota=Decimal("1000.00"),
    )

    zapis = ub.popraw_podstawe_etatu(
        conn, okno_id=wynik.id, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00")
    )
    assert zapis.do_korekty == ()


def test_zdublowany_pesel_nieaktywnej_osoby_wskazuje_przywrocenie_i_poprawe_nazwiska(tmp_path, conn):
    """Uwaga z recenzji 16: drugi profil z PESEL-em nieaktywnej osoby odmawia i mówi, jak ją przywrócić i jak
    poprawić nazwisko po przywróceniu. Rachunek: osoba nr `uid` (PESEL 12345678903 z helpera) dezaktywowana;
    dodanie tym samym PESEL-em odmawia kodem `podatki.zdublowany_pesel`, a komunikat zawiera polecenia
    `osoba-przywroc` i `osoba-popraw` z tym samym numerem."""
    uid = _osoba(conn)
    conn.execute("UPDATE ubezpieczony SET aktywny = 0 WHERE id = ?", (uid,))

    with pytest.raises(PodatkiError) as blad:
        _osoba(conn, imie="Anna", nazwisko="Nowak")

    assert blad.value.kod == "podatki.zdublowany_pesel"
    tekst = str(blad.value)
    assert f"osoba-przywroc --ubezpieczony {uid}" in tekst
    assert f"osoba-popraw --ubezpieczony {uid}" in tekst


def test_popraw_nazwisko_zmienia_dane_pit11_a_przed_zwraca_stare(tmp_path, conn):
    """Y14-17 test 1: osoba Jan Kowalski (PESEL 12345678903, fikcyjny z helpera) poprawiona na Nowak. Odczyt danych
    PIT-11 (`pit11.dane_osoby`) daje Nowak i ten sam PESEL. Stan sprzed zmiany, który usługa wpisuje do dziennika
    jako `dane_przed`, zwraca silnik: Kowalski. Rachunek: jeden wiersz, nazwisko zmienione, PESEL bez zmian."""
    uid = _osoba(conn)

    przed = ub.popraw_osobe(conn, ubezpieczony_id=uid, imie="Jan", nazwisko="Nowak")

    assert przed.nazwisko == "Kowalski"
    assert pit11.dane_osoby(conn, uid) == ("Jan", "Nowak", "12345678903")


def test_usun_podstawe_etatu_przywraca_pelne_skladki_za_wrzesien(tmp_path, conn):
    """Y07-30 test 2: właściciel od 2026-01 bez końca, zakres pełny, podstawa 5652,00 zł, etat 4806,00 zł od 2026-01.
    Za 2026-09 etat od minimum i zakres z chorobowym odmawia („nie są obowiązkowe”). Po usunięciu okna za wrzesień
    liczą się pełne składki. Rachunek (podstawa 5652,00): emerytalna 19,52 % = 1103,27; rentowa 8 % = 452,16;
    chorobowa 2,45 % = 138,474 → 138,47; wypadkowa 1,67 % = 94,3884 → 94,39."""
    _wlasciciel_z_okresem(
        conn, od=date(2026, 1, 1), do=None, zakres=PELNY_ZAKRES,
        podstawa_deklarowana="5652.00", podstawa_er_z_etatu="4806.00",
    )
    with pytest.raises(PodatkiError, match="nie są obowiązkowe"):
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    okno = conn.execute("SELECT id FROM podstawa_etatu").fetchone()[0]
    ub.usun_podstawe_etatu(conn, okno_id=okno, potwierdzam_korekte_dra=True)

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")

    assert (wynik.emerytalne, wynik.rentowe, wynik.chorobowe, wynik.wypadkowe) == (
        Decimal("1103.27"), Decimal("452.16"), Decimal("138.47"), Decimal("94.39"),
    )


def test_okres_dla_nieistniejacej_osoby_odmawia_czytelnie(conn):
    """Zły numer osoby przy okresie ubezpieczenia daje odmowę z komunikatem, a nie błąd klucza obcego z bazy.

    Ręcznie: w kartotece nie ma osoby 999, więc `zapisz_okres` odmawia przed zapisem i tabela zostaje pusta.
    Stary kod wpisuje wiersz do `okres_ubezpieczenia`, baza podnosi `sqlite3.IntegrityError`, więc asercja
    na `NieprawidloweDaneError` pada na nim."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        _okres(conn, 999)
    assert blad.value.kod == "podatki.okres_ubezpieczenia"
    assert conn.execute("SELECT COUNT(*) FROM okres_ubezpieczenia").fetchone()[0] == 0
