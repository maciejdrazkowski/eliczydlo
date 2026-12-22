"""Testy `podatki.profil` (ekran 21, migracja 0026) — CRUD i effective
dating profilu podatkowego. Blokady nakładania/otwartych okresów siedzą w
triggerach bazy (migracja 0026); te testy dowodzą, że kolizja dochodzi do
wołającego jako czytelny wyjątek domenowy, nie goły `sqlite3
.IntegrityError`."""

from __future__ import annotations

from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import pytest

from eliczydlo.core import db
from eliczydlo.podatki import profil
from eliczydlo.zlozenia import model as zlozenia_model


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz(conn, **nadpisz):
    pola = dict(
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    return profil.zapisz(conn, **pola)


def test_zapisz_zwraca_id_i_obowiazujacy_go_znajduje(tmp_path, conn):
    pid = _zapisz(conn)

    znaleziony = profil.obowiazujacy(conn, date(2026, 6, 1))

    assert znaleziony.id == pid
    assert znaleziony.forma_opodatkowania == "liniowy"
    assert znaleziony.biezacy is True


def test_obowiazuje_do_none_znaczy_naleza_do_kazdego_pozniejszego_dnia(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)

    # Dzień odległy o dekady wciąż jest objęty profilem otwartym — to jest
    # sedno effective dating: NULL nie znaczy "nie ten okres".
    znaleziony = profil.obowiazujacy(conn, date(2050, 1, 1))
    assert znaleziony.obowiazuje_do is None


def test_brak_profilu_na_dzien_rzuca_brak_profilu_error(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 6, 1), obowiazuje_do=None)

    with pytest.raises(PodatkiError, match="2026-01-01"):
        profil.obowiazujacy(conn, date(2026, 1, 1))


def test_nakladajace_sie_okresy_rzucaja_czytelny_blad_nie_integrity_error(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30))

    # Nowy profil zaczyna się W ŚRODKU istniejącego zamkniętego okresu.
    with pytest.raises(PodatkiError, match="nachodzi"):
        _zapisz(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)


def test_dwa_otwarte_profile_odmawiaja(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)

    with pytest.raises(PodatkiError):
        _zapisz(conn, obowiazuje_od=date(2026, 6, 1), obowiazuje_do=None)


def test_nieznana_forma_opodatkowania_odmawia_przed_baza(tmp_path, conn):
    with pytest.raises(NieprawidloweDaneError, match="ryczalt_uproszczony"):
        _zapisz(conn, forma_opodatkowania="ryczalt_uproszczony")


def test_zaplanuj_zmiane_domyka_poprzedni_dniem_wczesniejszym(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None, forma_opodatkowania="liniowy")

    nowy_id = profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US",
        adres_urzedu="X",
    )

    wszystkie = profil.lista(conn)
    assert len(wszystkie) == 2
    stary = next(p for p in wszystkie if p.id != nowy_id)
    nowy = next(p for p in wszystkie if p.id == nowy_id)
    assert stary.obowiazuje_do == date(2026, 12, 31)
    assert nowy.obowiazuje_do is None
    assert nowy.forma_opodatkowania == "skala"


@pytest.mark.parametrize(("poprzednia", "nowa"), [("liniowy", "skala"), ("skala", "liniowy")])
def test_zaplanuj_zmiane_miedzy_liniowym_a_skala_w_srodku_roku_odmawia(tmp_path, conn, poprzednia, nowa):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None, forma_opodatkowania=poprzednia)

    with pytest.raises(NieprawidloweDaneError, match="tylko od 1 stycznia"):
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 7, 1),
            forma_opodatkowania=nowa,
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="US",
            adres_urzedu="X",
        )
    assert [p.forma_opodatkowania for p in profil.lista(conn)] == [poprzednia]


def test_zaplanuj_zmiane_bez_odpowiedzi_zostawia_sposob_wplat_i_posrednika(conn):
    # Zmiana urzędu w środku roku nie przestawia po cichu zaliczek kwartalnych na miesięczne.
    zmiana = dict(status_vat="czynny", czestotliwosc_jpk="miesieczna", kod_urzedu_skarbowego="1435", nazwa_urzedu="US", adres_urzedu="X")
    profil.zaplanuj_zmiane(
        conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="liniowy", zaliczki_sposob="kwartalne",
        posrednik_art2pkt25b=True, **zmiana,
    )
    nowy_id = profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2026, 5, 1), forma_opodatkowania="liniowy", **zmiana)
    nowy = next(p for p in profil.lista(conn) if p.id == nowy_id)
    assert (nowy.zaliczki_sposob, nowy.posrednik_art2pkt25b) == ("kwartalne", True)


def test_zaplanuj_zmiane_bez_otwartego_profilu_po_prostu_zaklada(tmp_path, conn):
    nowy_id = profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US",
        adres_urzedu="X",
    )
    assert len(profil.lista(conn)) == 1
    assert profil.lista(conn)[0].id == nowy_id


def test_lista_malejaco_po_dacie_poczatku(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2024, 1, 1), obowiazuje_do=date(2024, 12, 31))
    _zapisz(conn, obowiazuje_od=date(2025, 1, 1), obowiazuje_do=date(2025, 12, 31))
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)

    wynik = profil.lista(conn)
    assert [p.obowiazuje_od.year for p in wynik] == [2026, 2025, 2024]


# --- korekta błędnie wpisanego profilu w miejscu (popraw) ---
#: Wartości dla korekty, które nie zmieniają ani okresu, ani metody kasowej.
_KOREKTA = dict(
    status_vat="czynny",
    czestotliwosc_jpk="miesieczna",
    kod_urzedu_skarbowego="1435",
    nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
    adres_urzedu="ul. Marszałkowska 100/102",
)


def test_popraw_zmienia_forme_w_miejscu_bez_nowego_wiersza(conn):
    pid = _zapisz(conn, forma_opodatkowania="liniowy")

    przed, po = profil.popraw(conn, profil_id=pid, forma_opodatkowania="skala", **_KOREKTA)

    assert (przed.forma_opodatkowania, po.forma_opodatkowania) == ("liniowy", "skala")
    assert po.id == pid
    assert (po.obowiazuje_od, po.obowiazuje_do) == (date(2026, 1, 1), None)
    assert len(profil.lista(conn)) == 1
    assert profil.obowiazujacy(conn, date(2026, 6, 1)).forma_opodatkowania == "skala"


def test_popraw_samej_formy_nie_blokuje_zlozonego_jpk(conn):
    # Forma liniowy i skala nie wchodzi do JPK_V7 (art. 9a PIT), więc złożony JPK za marzec nie blokuje zmiany formy.
    pid = _zapisz(conn, forma_opodatkowania="liniowy")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-04-25", status="przyjete", okres="2026-03"
    )

    przed, po = profil.popraw(conn, profil_id=pid, forma_opodatkowania="skala", **_KOREKTA)

    assert (przed.forma_opodatkowania, po.forma_opodatkowania) == ("liniowy", "skala")
    assert _wiersze(conn) == [(pid, "2026-01-01", None, "skala", "1435")]


def test_popraw_nie_liczy_odrzuconego_ani_zlozenia_sprzed_profilu(conn):
    # Kontrola: JPK za grudzień 2025 jest sprzed profilu od 2026-01-01, a za marzec 2026 odrzucony.
    pid = _zapisz(conn, forma_opodatkowania="liniowy")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-01-25", status="przyjete", okres="2025-12"
    )
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-04-25", status="odrzucone", okres="2026-03"
    )

    _, po = profil.popraw(conn, profil_id=pid, forma_opodatkowania="skala", **_KOREKTA)

    assert po.forma_opodatkowania == "skala"


def test_popraw_odmawia_gdy_zlozono_zeznanie_roczne_za_rok_okresu(conn):
    pid = _zapisz(conn, forma_opodatkowania="liniowy")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="PIT-36L", zlozono="2027-04-30", status="przyjete", okres="2026"
    )

    with pytest.raises(PodatkiError, match="PIT-36L za 2026"):
        profil.popraw(conn, profil_id=pid, forma_opodatkowania="skala", **_KOREKTA)


def test_popraw_pilnuje_metody_kasowej_przy_zmianie_czestotliwosci(conn):
    # Kwartalny JPK z metodą kasową „tak”: zmiana na miesięczny to sprzeczność, więc odmowa.
    pid = _zapisz(conn, czestotliwosc_jpk="kwartalna", metoda_kasowa=True)

    with pytest.raises(NieprawidloweDaneError, match="wymaga rozliczania kwartalnego"):
        profil.popraw(conn, profil_id=pid, forma_opodatkowania="liniowy", **{**_KOREKTA, "czestotliwosc_jpk": "miesieczna"})
    assert profil.lista(conn)[0].czestotliwosc_jpk == "kwartalna"


# --- art. 18a Ordynacji: zmiana urzędu po okresie liczy się przez kod urzędu, nie przez nowy profil ---


def test_nowy_profil_tego_samego_urzedu_po_okresie_nie_przenosi_okresu(conn):
    # Przeprowadzka z 1435 do 2213 w marcu 2026 jest W TRAKCIE roku, więc art. 18 zostawia 1435.
    # Od 2027-01-01 nowy profil ma tylko inną formę, urząd nadal 2213: rok 2026 nie może przejść na 2213.
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), kod_urzedu_skarbowego="1435")
    profil.zaplanuj_zmiane(
        conn, obowiazuje_od=date(2026, 3, 1), forma_opodatkowania="liniowy", status_vat="czynny",
        czestotliwosc_jpk="miesieczna", kod_urzedu_skarbowego="2213", nazwa_urzedu="US B", adres_urzedu="ul. B 1",
    )
    profil.zaplanuj_zmiane(
        conn, obowiazuje_od=date(2027, 1, 1), forma_opodatkowania="skala", status_vat="czynny",
        czestotliwosc_jpk="miesieczna", kod_urzedu_skarbowego="2213", nazwa_urzedu="US B", adres_urzedu="ul. B 1",
    )

    wynik = profil.obowiazujacy_dla_okresu(conn, date(2026, 1, 1), date(2026, 12, 31), date(2027, 4, 10))

    assert wynik.kod_urzedu_skarbowego == "1435"


def test_zmiana_urzedu_po_okresie_przenosi_okres_na_nowy_urzad(conn):
    # Przeprowadzka z 1435 do 2213 od 2027-02-01, po końcu roku 2026: art. 18a, rok 2026 idzie do 2213.
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), kod_urzedu_skarbowego="1435")
    profil.zaplanuj_zmiane(
        conn, obowiazuje_od=date(2027, 2, 1), forma_opodatkowania="liniowy", status_vat="czynny",
        czestotliwosc_jpk="miesieczna", kod_urzedu_skarbowego="2213", nazwa_urzedu="US B", adres_urzedu="ul. B 1",
    )

    wynik = profil.obowiazujacy_dla_okresu(conn, date(2026, 1, 1), date(2026, 12, 31), date(2027, 3, 10))

    assert wynik.kod_urzedu_skarbowego == "2213"


@pytest.mark.parametrize("sposob_przed, sposob_po", [("uproszczone", "kwartalne"), (None, "uproszczone")])
def test_zmiana_sposobu_zaliczek_uproszczonych_w_srodku_roku_odmawia_bez_zapisu(conn, sposob_przed, sposob_po):
    # Uproszczona forma obowiązuje przez cały rok podatkowy (art. 44 ust. 6c pkt 2 PIT), więc zmiana od 1 lipca
    # to odmowa. Odmowa nie zamyka profilu otwartego: nic nie zostaje zapisane.
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), zaliczki_sposob=sposob_przed)
    with pytest.raises(NieprawidloweDaneError, match="cały rok podatkowy"):
        profil.zaplanuj_zmiane(
            conn, obowiazuje_od=date(2026, 7, 1), forma_opodatkowania="liniowy", status_vat="czynny",
            czestotliwosc_jpk="miesieczna", kod_urzedu_skarbowego="1435", nazwa_urzedu="US", adres_urzedu="X",
            zaliczki_sposob=sposob_po,
        )
    assert [(p.obowiazuje_do, p.zaliczki_sposob) for p in profil.lista(conn)] == [(None, sposob_przed)]


def test_zmiana_sposobu_zaliczek_uproszczonych_od_stycznia_przechodzi(conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), zaliczki_sposob="uproszczone")
    nowy_id = profil.zaplanuj_zmiane(
        conn, obowiazuje_od=date(2027, 1, 1), forma_opodatkowania="liniowy", status_vat="czynny",
        czestotliwosc_jpk="miesieczna", kod_urzedu_skarbowego="1435", nazwa_urzedu="US", adres_urzedu="X",
        zaliczki_sposob="kwartalne",
    )
    nowy = next(p for p in profil.lista(conn) if p.id == nowy_id)
    assert nowy.zaliczki_sposob == "kwartalne"


def test_popraw_na_uproszczone_zapisuje_z_ostrzezeniem_gdy_sasiad_ma_inny_sposob(conn):
    """Korekta na uproszczone obok sasiada na miesięcznych nie jest odmową: zapis przechodzi, a `sprzeczne_z_profilem`
    wymienia sasiada, żeby ostrzec. Rok z takimi profilami nie ma zaliczek ani PIT-36L (`sprzeczne_sposoby_zaliczek_roku`).
    Przed poprawką `popraw` odmawiał, więc ten test na starym kodzie pada."""
    pierwszy = _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), zaliczki_sposob="miesieczne")
    pid = _zapisz(conn, obowiazuje_od=date(2026, 7, 1), zaliczki_sposob="miesieczne")

    _, po = profil.popraw(conn, profil_id=pid, forma_opodatkowania="liniowy", zaliczki_sposob="uproszczone", **_KOREKTA)

    assert po.zaliczki_sposob == "uproszczone"
    assert [s.id for s in profil.sprzeczne_z_profilem(conn, po)] == [pierwszy]
    assert [s.id for s in profil.sprzeczne_sposoby_zaliczek_roku(conn, 2026)] == [pierwszy, pid]


def test_dwa_profile_roku_z_uproszczonym_poprawiane_po_kolei_ostrzegaja_tylko_pierwsza_korekta(conn):
    """Oba profile roku 2026 mają ten sam błędny sposób „uproszczone”. Przed poprawką każda korekta jednego z nich
    była odmową z powodu drugiego, więc błędu nie dawało się poprawić. Teraz pierwsza korekta przechodzi z ostrzeżeniem
    (drugi profil się różni), druga już nie (pierwszy jest zgodny), a rok jest spójny."""
    pierwszy = _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), zaliczki_sposob="uproszczone")
    drugi = _zapisz(conn, obowiazuje_od=date(2026, 7, 1), zaliczki_sposob="uproszczone")

    _, po_pierwszy = profil.popraw(
        conn, profil_id=pierwszy, forma_opodatkowania="liniowy", zaliczki_sposob="miesieczne", **_KOREKTA
    )
    assert [s.id for s in profil.sprzeczne_z_profilem(conn, po_pierwszy)] == [drugi]
    assert profil.sprzeczne_sposoby_zaliczek_roku(conn, 2026) != ()

    _, po_drugi = profil.popraw(
        conn, profil_id=drugi, forma_opodatkowania="liniowy", zaliczki_sposob="miesieczne", **_KOREKTA
    )
    assert profil.sprzeczne_z_profilem(conn, po_drugi) == ()
    assert profil.sprzeczne_sposoby_zaliczek_roku(conn, 2026) == ()
    assert [p.zaliczki_sposob for p in profil.lista(conn)] == ["miesieczne", "miesieczne"]


def test_korekta_z_ryczaltu_na_liniowy_obok_uproszczone_ostrzega(conn):
    """Przed poprawką korekta pomijała kontrolę, gdy forma PRZED korektą była ryczałtem, więc profil z ryczałtu
    przechodził na liniowy obok „uproszczone” bez ostrzeżenia. Teraz sprawdza sposób po korekcie z sasiadami nieryczałtowymi."""
    uproszczony = _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), zaliczki_sposob="uproszczone")
    ryczaltowy = _zapisz(conn, obowiazuje_od=date(2026, 7, 1), forma_opodatkowania="ryczalt")

    _, po = profil.popraw(
        conn, profil_id=ryczaltowy, forma_opodatkowania="liniowy", zaliczki_sposob="miesieczne", **_KOREKTA
    )

    assert [s.id for s in profil.sprzeczne_z_profilem(conn, po)] == [uproszczony]


def test_popraw_na_uproszczone_zgodne_z_sasiadem_tego_roku_przechodzi(conn):
    """Poprzedni profil tego roku ma już uproszczone, więc korekta profilu od 1 lipca na ten sam sposób nie rozdziela roku."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30), zaliczki_sposob="uproszczone")
    pid = _zapisz(conn, obowiazuje_od=date(2026, 7, 1), zaliczki_sposob="miesieczne")

    _, po = profil.popraw(conn, profil_id=pid, forma_opodatkowania="liniowy", zaliczki_sposob="uproszczone", **_KOREKTA)

    assert po.zaliczki_sposob == "uproszczone"


# --- brak wartości zostawia zapisaną; czyszczenie tylko jawnym wyborem ---


def test_popraw_bez_nip_i_wylaczen_zostawia_zapisane(conn):
    """Przed poprawką `popraw` traktował brak NIP i brak wyłączeń jak wyczyszczenie i kasował je po cichu."""
    pid = _zapisz(conn, status_vat="czynny", nip_urzedu="1234567890", wylaczenia_art113=("akcyza",))

    _, po = profil.popraw(conn, profil_id=pid, forma_opodatkowania="liniowy", **_KOREKTA)

    assert (po.nip_urzedu, po.wylaczenia_art113) == ("1234567890", ("akcyza",))


def test_popraw_wyczysc_nip_kasuje_tylko_jawnie(conn):
    pid = _zapisz(conn, nip_urzedu="1234567890")

    _, po = profil.popraw(conn, profil_id=pid, forma_opodatkowania="liniowy", wyczysc_nip=True, **_KOREKTA)

    assert po.nip_urzedu is None


def test_popraw_nip_i_jego_wyczyszczenie_razem_odmawia_bez_zapisu(conn):
    pid = _zapisz(conn, nip_urzedu="1234567890")

    with pytest.raises(NieprawidloweDaneError, match="Wybierz jedno"):
        profil.popraw(
            conn, profil_id=pid, forma_opodatkowania="liniowy", nip_urzedu="9999999999", wyczysc_nip=True, **_KOREKTA
        )
    assert profil.lista(conn)[0].nip_urzedu == "1234567890"


def test_popraw_wyczyszczenie_wylaczen_przy_zwolnieniu_odmawia_bez_zapisu(conn):
    """Zwolniony musi mieć odpowiedź o wyłączenia (art. 113 ust. 13), więc jej wyczyszczenie to odmowa."""
    pid = _zapisz(conn, status_vat="zwolniony", wylaczenia_art113=())

    with pytest.raises(NieprawidloweDaneError, match="wymaga odpowiedzi"):
        profil.popraw(
            conn,
            profil_id=pid,
            forma_opodatkowania="liniowy",
            wyczysc_wylaczenia_art113=True,
            **{**_KOREKTA, "status_vat": "zwolniony"},
        )
    assert profil.lista(conn)[0].wylaczenia_art113 == ()


# --- metoda kasowa przyjmowana w korekcie tylko wtedy, gdy zapisanej brak ---


def test_popraw_przyjmuje_metode_kasowa_gdy_zapisanej_brak(conn):
    """Przed poprawką kwartalny JPK bez odpowiedzi nie dało się poprawić: `popraw` nie miał parametru metody,
    a odmowa radziła podać `--metoda-kasowa`, którego korekta nie znała."""
    pid = _zapisz(conn, status_vat="niezarejestrowany", czestotliwosc_jpk="kwartalna")

    _, po = profil.popraw(
        conn,
        profil_id=pid,
        forma_opodatkowania="liniowy",
        metoda_kasowa=True,
        **{**_KOREKTA, "czestotliwosc_jpk": "kwartalna"},
    )

    assert po.metoda_kasowa is True


def test_popraw_nie_zmienia_zapisanej_metody_kasowej(conn):
    """Zmianę zapisanej odpowiedzi robi tylko `ustaw_metode_kasowa`. Brak odpowiedzi w korekcie zostawia ją."""
    pid = _zapisz(conn, czestotliwosc_jpk="kwartalna", metoda_kasowa=True)
    kwartalny = {**_KOREKTA, "czestotliwosc_jpk": "kwartalna"}

    with pytest.raises(NieprawidloweDaneError, match="ustaw-metode-kasowa"):
        profil.popraw(conn, profil_id=pid, forma_opodatkowania="liniowy", metoda_kasowa=False, **kwartalny)
    assert profil.lista(conn)[0].metoda_kasowa is True

    _, po = profil.popraw(conn, profil_id=pid, forma_opodatkowania="liniowy", **kwartalny)
    assert po.metoda_kasowa is True


# --- zmiana formy, jedna forma w roku i powrót na miesięczne (uwagi 4, 6 i 8) ---

#: Dane zmiany takie jak w `_zapisz` (domyślne), żeby zmiana dotyczyła tylko tego, co jawnie podano.
_ZMIANA = dict(
    status_vat="czynny",
    czestotliwosc_jpk="miesieczna",
    kod_urzedu_skarbowego="1435",
    nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
    adres_urzedu="ul. Marszałkowska 100/102",
)


def _wiersze(conn) -> list[tuple]:
    """Stan tabeli profili: id, początek, koniec, forma i kod urzędu. Asercje idą po wierszach w bazie."""
    return [
        tuple(w)
        for w in conn.execute(
            "SELECT id, obowiazuje_od, obowiazuje_do, forma_opodatkowania, kod_urzedu_skarbowego "
            "FROM profil_podatkowy ORDER BY obowiazuje_od"
        ).fetchall()
    ]


def test_popraw_zmiany_urzedu_z_zlozonym_jpk_odmawia_bez_zapisu(conn):
    # Urząd wchodzi do JPK, więc zmiana urzędu razem z formą za okres ze złożonym JPK jest odmową. Wiersz zostaje.
    pid = _zapisz(conn, forma_opodatkowania="liniowy")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-04-25", status="przyjete", okres="2026-03"
    )

    with pytest.raises(PodatkiError, match="JPK_V7M za 2026-03"):
        profil.popraw(
            conn, profil_id=pid, forma_opodatkowania="skala", **{**_KOREKTA, "kod_urzedu_skarbowego": "2213"}
        )
    assert _wiersze(conn) == [(pid, "2026-01-01", None, "liniowy", "1435")]


def test_zaplanuj_od_stycznia_dzieli_profil_i_zmienia_forme_calego_roku(conn):
    # Profil z poprzedniego roku (do 28.02) oddaje 1.01 swój ogon nowemu profilowi, a profil od 1.03 dostaje formę
    # skali z zachowaniem swojego urzędu i dat. Ręcznie: rok 2026 ma dwa profile skali, rok 2025 zostaje liniowy.
    z = _zapisz(conn, obowiazuje_od=date(2025, 11, 1), obowiazuje_do=date(2026, 2, 28))
    p2 = _zapisz(
        conn, obowiazuje_od=date(2026, 3, 1), kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Kraków", adres_urzedu="ul. Testowa 1",
    )

    nowy = profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="skala", **_ZMIANA)

    assert _wiersze(conn) == [
        (z, "2025-11-01", "2025-12-31", "liniowy", "1435"),
        (nowy, "2026-01-01", "2026-02-28", "skala", "1435"),
        (p2, "2026-03-01", None, "skala", "2213"),
    ]


def test_zaplanuj_od_stycznia_odmawia_gdy_zeznanie_roczne_zlozone_bez_zapisu(conn):
    z = _zapisz(conn, obowiazuje_od=date(2025, 11, 1), obowiazuje_do=date(2026, 2, 28))
    p2 = _zapisz(conn, obowiazuje_od=date(2026, 3, 1), kod_urzedu_skarbowego="2213")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="PIT-36L", zlozono="2027-04-30", status="przyjete", okres="2026"
    )

    with pytest.raises(PodatkiError, match="PIT-36L za 2026"):
        profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="skala", **_ZMIANA)
    assert _wiersze(conn) == [
        (z, "2025-11-01", "2026-02-28", "liniowy", "1435"),
        (p2, "2026-03-01", None, "liniowy", "2213"),
    ]


def test_zaplanuj_od_stycznia_przed_profilem_roku_dzieli_rok(conn):
    # Brak profilu obejmującego 1.01: nowy profil kończy się dniem przed profilem od 1.03, a ten dostaje skalę.
    p1 = _zapisz(conn, obowiazuje_od=date(2026, 3, 1))

    nowy = profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="skala", **_ZMIANA)

    assert _wiersze(conn) == [
        (nowy, "2026-01-01", "2026-02-28", "skala", "1435"),
        (p1, "2026-03-01", None, "skala", "1435"),
    ]


def test_zaplanuj_od_stycznia_naprawia_rok_z_mieszana_forma(conn):
    # Trzy profile roku 2026: liniowy, ryczałt, liniowy. Korekta jednego profilu nie da jednej formy, więc odmawia,
    # a zaplanowana zmiana od 1 stycznia (z danymi pierwszego profilu) zmienia formę całego roku.
    p1 = _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30))
    p2 = _zapisz(conn, obowiazuje_od=date(2026, 7, 1), obowiazuje_do=date(2026, 7, 31), forma_opodatkowania="ryczalt")
    p3 = _zapisz(conn, obowiazuje_od=date(2026, 8, 1))

    with pytest.raises(NieprawidloweDaneError, match="dwie formy PIT"):
        profil.popraw(conn, profil_id=p3, forma_opodatkowania="skala", **_KOREKTA)
    assert [w[3] for w in _wiersze(conn)] == ["liniowy", "ryczalt", "liniowy"]

    nowy = profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="skala", **_ZMIANA)

    assert nowy == p1
    assert _wiersze(conn) == [
        (p1, "2026-01-01", "2026-06-30", "skala", "1435"),
        (p2, "2026-07-01", "2026-07-31", "ryczalt", "1435"),
        (p3, "2026-08-01", None, "skala", "1435"),
    ]


def test_zaplanuj_skale_obok_liniowego_w_tym_samym_roku_odmawia_bez_zapisu(conn):
    liniowy = _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30))
    ryczalt = _zapisz(conn, obowiazuje_od=date(2026, 7, 1), forma_opodatkowania="ryczalt")

    with pytest.raises(NieprawidloweDaneError, match="dwie formy PIT") as blad:
        profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2026, 8, 1), forma_opodatkowania="skala", **_ZMIANA)

    assert "--od 2026-01-01 --forma-opodatkowania skala" in str(blad.value)
    assert _wiersze(conn) == [
        (liniowy, "2026-01-01", "2026-06-30", "liniowy", "1435"),
        (ryczalt, "2026-07-01", None, "ryczalt", "1435"),
    ]


def test_popraw_powrotu_na_miesieczne_przed_4_kwartalami_odmawia_bez_zapisu(conn):
    pid = _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    with pytest.raises(NieprawidloweDaneError, match="najwcześniej od 2027-01-01"):
        profil.popraw(
            conn, profil_id=pid, forma_opodatkowania="liniowy", **{**_KOREKTA, "czestotliwosc_jpk": "miesieczna"}
        )
    assert _wiersze(conn) == [(pid, "2026-01-01", None, "liniowy", "1435")]


def test_popraw_powrotu_po_4_kwartalach_przechodzi(conn):
    _zapisz(
        conn, obowiazuje_od=date(2025, 1, 1), obowiazuje_do=date(2025, 12, 31),
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
    )
    pid = _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    _, po = profil.popraw(
        conn, profil_id=pid, forma_opodatkowania="liniowy", **{**_KOREKTA, "czestotliwosc_jpk": "miesieczna"}
    )

    assert po.czestotliwosc_jpk == "miesieczna"


def test_seria_kwartalna_przerywa_sie_na_profilu_bez_statusu_czynny(conn):
    # Zwolniony okres w 2026 przerywa serię kwartalną: kwartalna od 1.07.2026 ma 4 kwartały dopiero od 1.07.2027,
    # a nie od 1.01.2026 (wtedy kwartały z 2025 zaliczyłyby się wstecz).
    p0 = _zapisz(conn, obowiazuje_od=date(2025, 1, 1), obowiazuje_do=date(2025, 12, 31),
                 czestotliwosc_jpk="kwartalna", metoda_kasowa=False)
    p1 = _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30),
                 status_vat="zwolniony", czestotliwosc_jpk="kwartalna", wylaczenia_art113=())
    p2 = _zapisz(conn, obowiazuje_od=date(2026, 7, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)
    stan = [
        (p0, "2025-01-01", "2025-12-31", "liniowy", "1435"),
        (p1, "2026-01-01", "2026-06-30", "liniowy", "1435"),
        (p2, "2026-07-01", None, "liniowy", "1435"),
    ]

    with pytest.raises(NieprawidloweDaneError, match="najwcześniej od 2027-07-01"):
        profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2027, 1, 1), forma_opodatkowania="liniowy", **_ZMIANA)
    assert _wiersze(conn) == stan

    profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2027, 7, 1), forma_opodatkowania="liniowy", **_ZMIANA)
    assert [w[2] for w in _wiersze(conn)][-1] is None


def test_zaplanuj_zmiane_w_srodku_roku_odmawia_gdy_ogon_zlozony_bez_zapisu(conn):
    # Nowy profil od 1.03.2027 przejmuje ogon otwartego profilu. JPK za marzec 2027 jest już złożony, więc odmowa,
    # a otwarty profil zostaje bez zmian.
    otwarty = _zapisz(conn, obowiazuje_od=date(2026, 1, 1))
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2027-04-25", status="przyjete", okres="2027-03"
    )

    with pytest.raises(PodatkiError, match="JPK_V7M za 2027-03"):
        profil.zaplanuj_zmiane(
            conn, obowiazuje_od=date(2027, 3, 1), forma_opodatkowania="liniowy",
            **{**_ZMIANA, "kod_urzedu_skarbowego": "2213"},
        )
    assert _wiersze(conn) == [(otwarty, "2026-01-01", None, "liniowy", "1435")]
