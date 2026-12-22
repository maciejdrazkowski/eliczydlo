"""Testy: `podatki.profil.obowiazujacy_dla_okresu` (reguła dwupoziomowa
art. 18/18a Ordynacji podatkowej) i pierwszeństwo profilu nad
`core.config.Konfiguracja` (`status_vat_biezacy`, `kod_urzedu_dla_okresu`).

Gałąź po gałęzi: brak zmiany; zmiana W TRAKCIE okresu;
zmiana PO okresie a PRZED wygenerowaniem; dwie zmiany po obu stronach
granicy okresu — ten ostatni jest tym, który odróżnia regułę dwupoziomową
od obu jej uproszczeń ("zawsze pierwszy dzień okresu" i "zawsze dzień
wytworzenia"), więc jest tu wprost, nie domyślony z pozostałych."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import profil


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


def _cfg(tmp_path, *, status_vat: str = "niezarejestrowany", kod_urzedu: str = "") -> Konfiguracja:
    dane_surowe: dict = {"dzialalnosc": {"status_vat": status_vat}}
    if kod_urzedu:
        dane_surowe["jpk"] = {"kod_urzedu_skarbowego": kod_urzedu}
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane_surowe)


# --- obowiazujacy_dla_okresu: gałąź po gałęzi ---

# Okres testowy: styczeń 2026 (pierwszy=01-01, ostatni=01-31).
_PIERWSZY = date(2026, 1, 1)
_OSTATNI = date(2026, 1, 31)


def test_brak_zmiany_zwraca_jedyny_profil(conn):
    pid = _zapisz(conn, obowiazuje_od=_PIERWSZY, kod_urzedu_skarbowego="1435")

    wynik = profil.obowiazujacy_dla_okresu(conn, _PIERWSZY, _OSTATNI, date(2026, 2, 20))

    assert wynik.id == pid
    assert wynik.kod_urzedu_skarbowego == "1435"


def test_zmiana_w_trakcie_okresu_trzyma_urzad_z_pierwszego_dnia(conn):
    """Art. 18: przeprowadzka W TRAKCIE okresu nie dzieli go — dla
    całego okresu (także po jego końcu) liczy się urząd sprzed
    przeprowadzki."""
    id_a = _zapisz(conn, obowiazuje_od=_PIERWSZY, kod_urzedu_skarbowego="1435")
    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 1, 15),  # W TRAKCIE stycznia
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="9999",
        nazwa_urzedu="Urząd Skarbowy Nowy",
        adres_urzedu="ul. Nowa 1",
    )

    # Generowanie DEKLARACJI za styczeń dzieje się w lutym — a mimo to
    # obowiązuje urząd sprzed przeprowadzki (id_a), bo zdarzenie zaszło
    # W TRAKCIE okresu, nie po jego końcu.
    wynik = profil.obowiazujacy_dla_okresu(conn, _PIERWSZY, _OSTATNI, date(2026, 2, 20))

    assert wynik.id == id_a
    assert wynik.kod_urzedu_skarbowego == "1435"


def test_zmiana_po_okresie_a_przed_wytworzeniem_uzywa_nowego(conn):
    """Art. 18a: przeprowadzka PO zakończeniu okresu, a PRZED
    wygenerowaniem dokumentu za ten okres, nadpisuje urząd na bieżący."""
    _zapisz(conn, obowiazuje_od=_PIERWSZY, kod_urzedu_skarbowego="1435")
    id_b = profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 2, 10),  # PO zakończeniu stycznia
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="9999",
        nazwa_urzedu="Urząd Skarbowy Nowy",
        adres_urzedu="ul. Nowa 1",
    )

    wynik = profil.obowiazujacy_dla_okresu(conn, _PIERWSZY, _OSTATNI, date(2026, 2, 20))

    assert wynik.id == id_b
    assert wynik.kod_urzedu_skarbowego == "9999"


def test_zmiana_po_okresie_o_tym_samym_kodzie_co_w_okresie_nie_rusza_urzedu(conn):
    """Art. 18a rusza urząd tylko wtedy, gdy zdarzenie po okresie zmienia właściwość. Przeprowadzka
    15.06.2026 z 1435 na 1436 jest W TRAKCIE roku. Profil od 1.01.2027 z tym samym kodem 1436 nie jest takim
    zdarzeniem: JPK za 2026 dostaje urząd z 1 stycznia 2026, czyli 1435."""
    id_a = _zapisz(conn, obowiazuje_od=_PIERWSZY, kod_urzedu_skarbowego="1435")
    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 6, 15),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1436",
        nazwa_urzedu="Urząd B",
        adres_urzedu="ul. B 1",
    )
    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1436",
        nazwa_urzedu="Urząd B",
        adres_urzedu="ul. B 1",
    )

    wynik = profil.obowiazujacy_dla_okresu(conn, date(2026, 1, 1), date(2026, 12, 31), date(2027, 2, 10))

    assert wynik.id == id_a
    assert wynik.kod_urzedu_skarbowego == "1435"


def test_dwie_zmiany_po_obu_stronach_granicy_zwraca_najnowsza(conn):
    """Test rozstrzygający: odróżnia regułę dwupoziomową od obu jej
    uproszczeń. "Zawsze pierwszy dzień okresu" zwróciłby A. "Zawsze dzień
    wytworzenia" zgadłby C przypadkiem, ale z niewłaściwego powodu (nie
    sprawdzając, KIEDY zaszła zmiana) — dopiero profil B, gdyby reguła była
    "czy cokolwiek się zmieniło w trakcie okresu", pokazałby różnicę: B
    zaczyna się W TRAKCIE okresu (art. 18, nieistotne), C zaczyna się PO
    okresie (art. 18a, rozstrzygające)."""
    id_a = _zapisz(conn, obowiazuje_od=_PIERWSZY, kod_urzedu_skarbowego="1111")
    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 1, 15),  # W TRAKCIE stycznia — B
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2222",
        nazwa_urzedu="Urząd B",
        adres_urzedu="ul. B 1",
    )
    id_c = profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 2, 10),  # PO zakończeniu stycznia — C
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="3333",
        nazwa_urzedu="Urząd C",
        adres_urzedu="ul. C 1",
    )

    wynik = profil.obowiazujacy_dla_okresu(conn, _PIERWSZY, _OSTATNI, date(2026, 2, 20))

    assert wynik.id == id_c
    assert wynik.id != id_a
    assert wynik.kod_urzedu_skarbowego == "3333"


def test_brak_profilu_na_pierwszy_dzien_okresu_rzuca(conn):
    """Dzień wytworzenia 20.03.2026 JEST objęty profilem, więc jedyną przyczyną odmowy jest brak profilu
    1.01.2026. Bez tej odmowy funkcja wzięłaby urząd z 20.03 i nie zgłosiłaby błędu."""
    _zapisz(conn, obowiazuje_od=date(2026, 3, 1), kod_urzedu_skarbowego="1435")

    with pytest.raises(PodatkiError, match="2026-01-01"):
        profil.obowiazujacy_dla_okresu(conn, _PIERWSZY, _OSTATNI, date(2026, 3, 20))


def test_brak_profilu_na_dzien_wytworzenia_rzuca(conn):
    _zapisz(
        conn,
        obowiazuje_od=_PIERWSZY,
        obowiazuje_do=date(2026, 1, 31),
        kod_urzedu_skarbowego="1435",
    )
    # Profil zamknięty 2026-01-31, nic nie obejmuje dnia wytworzenia.

    with pytest.raises(PodatkiError):
        profil.obowiazujacy_dla_okresu(conn, _PIERWSZY, _OSTATNI, date(2026, 2, 20))


# --- Pierwszeństwo profilu nad `Konfiguracja` ---


def test_status_vat_biezacy_profil_wygrywa_nad_config(tmp_path, conn):
    # "zwolniony" to trzecia wartość, której `config.toml`/`Konfiguracja`
    # w ogóle nie umie wyrazić — dowód, że to NAPRAWDĘ profil odpowiada,
    # nie przypadkowa zgodność dwóch dwuwartościowych pól.
    _zapisz(conn, status_vat="zwolniony")
    cfg = _cfg(tmp_path, status_vat="czynny")

    assert profil.status_vat_biezacy(cfg, conn, date(2026, 6, 1)) == "zwolniony"


def test_status_vat_biezacy_spada_na_config_gdy_brak_profilu(tmp_path, conn):
    cfg = _cfg(tmp_path, status_vat="czynny")

    assert profil.status_vat_biezacy(cfg, conn, date(2026, 6, 1)) == "czynny"


def test_kod_urzedu_dla_okresu_profil_wygrywa_nad_config(tmp_path, conn):
    _zapisz(conn, kod_urzedu_skarbowego="9999")
    cfg = _cfg(tmp_path, kod_urzedu="1435")

    wynik = profil.kod_urzedu_dla_okresu(
        cfg, conn, pierwszy_dzien_okresu=_PIERWSZY, ostatni_dzien_okresu=_OSTATNI,
        data_wytworzenia=date(2026, 2, 20),
    )

    assert wynik == "9999"


def test_kod_urzedu_dla_okresu_spada_na_config_gdy_brak_profilu(tmp_path, conn):
    cfg = _cfg(tmp_path, kod_urzedu="1435")

    wynik = profil.kod_urzedu_dla_okresu(
        cfg, conn, pierwszy_dzien_okresu=_PIERWSZY, ostatni_dzien_okresu=_OSTATNI,
        data_wytworzenia=date(2026, 2, 20),
    )

    assert wynik == "1435"


def test_kod_urzedu_dla_okresu_config_pusty_i_brak_profilu_rzuca_konfiguracjaerror(tmp_path, conn):
    """Zachowanie sprzed zachowane: profil nieosiągalny + config.toml
    puste = czytelny wyjątek, nigdy cichy pusty string."""
    cfg = _cfg(tmp_path, kod_urzedu="")

    with pytest.raises(KonfiguracjaError):
        profil.kod_urzedu_dla_okresu(
            cfg, conn, pierwszy_dzien_okresu=_PIERWSZY, ostatni_dzien_okresu=_OSTATNI,
            data_wytworzenia=date(2026, 2, 20),
        )


# --- jpk_kwartalny: metoda z dni czynnych, tri-stan, brak zgadywania ---

_OD_DZIALALNOSCI = date(2026, 1, 1)


def test_jpk_kwartalny_caly_miesiac_kwartalny_daje_true(conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None, czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    assert profil.jpk_kwartalny(conn, "2026-08", _OD_DZIALALNOSCI) is True


def test_jpk_kwartalny_caly_miesiac_miesieczny_daje_false(conn):
    _zapisz(conn, czestotliwosc_jpk="miesieczna")

    assert profil.jpk_kwartalny(conn, "2026-08", _OD_DZIALALNOSCI) is False


def test_jpk_kwartalny_zmiana_metody_w_trakcie_miesiaca_daje_none(conn):
    """Kwartalna do 14.08, miesięczna od 15.08: sierpień ma dni obu metod, więc
    program nie zgaduje (`None`). Stara reguła `kwartalna wygrywa` gubiła wpłatę
    cicho; teraz wołający odmawia z komunikatem.

    `zapisz` takiej zmiany dziś nie przyjmuje (`_sprawdz_granice_sasiadow`), więc stan
    wpisano wprost, tak jak trafił do bazy przed tą regułą. Test sprawdza, że czytanie
    takiego stanu nadal nie zgaduje."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 8, 14),
            czestotliwosc_jpk="kwartalna", metoda_kasowa=False)
    conn.execute(
        "INSERT INTO profil_podatkowy (obowiazuje_od, obowiazuje_do, forma_opodatkowania, status_vat, "
        "czestotliwosc_jpk, kod_urzedu_skarbowego, nazwa_urzedu, adres_urzedu, nip_urzedu, "
        "wylaczenia_art113, metoda_kasowa, wplaty_ryczaltu, zaliczki_sposob, posrednik_art2pkt25b) "
        "VALUES ('2026-08-15', NULL, 'liniowy', 'czynny', 'miesieczna', '1435', "
        "'Urząd Skarbowy Warszawa-Śródmieście', 'ul. Marszałkowska 100/102', NULL, NULL, NULL, "
        "'miesieczna', NULL, NULL)"
    )

    assert profil.jpk_kwartalny(conn, "2026-08", _OD_DZIALALNOSCI) is None
    # Wrzesień jest już w całości miesięczny: metoda jednoznaczna.
    assert profil.jpk_kwartalny(conn, "2026-09", _OD_DZIALALNOSCI) is False


def test_rejestracja_vat_w_srodku_kwartalu_nie_jest_zmiana_metody(conn):
    # Profil niezarejestrowany ma częstotliwość tylko jako wypełniacz pola wymaganego.
    # Rejestracja czynnym profilem w środku kwartału nie zmienia metody, więc przechodzi.
    _zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
    )

    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 8, 15),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    assert [p.status_vat for p in profil.lista(conn)] == ["czynny", "niezarejestrowany"]


def test_zaplanuj_zmiane_metody_w_srodku_kwartalu_odmawia(conn):
    """Zmiana metody 15.08 (w trakcie kwartału) odrzucana przy zapisie: art. 99 ust. 3
    zmienia metodę tylko od początku kwartału. Profil zostaje bez zmian."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    with pytest.raises(NieprawidloweDaneError, match="od pierwszego dnia kwartału"):
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 8, 15),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
        )
    assert [p.czestotliwosc_jpk for p in profil.lista(conn)] == ["kwartalna"]


def test_zaplanuj_zmiane_metody_od_poczatku_kwartalu_przechodzi(conn):
    """Powrót po 4 pełnych kwartałach z deklaracjami kwartalnymi (art. 99 ust. 4 ustawy o VAT): kwartalna
    od 1.01.2026 obejmuje Q1-Q4 2026, więc miesięczna od 1.01.2027. Grudzień 2026 nadal kwartalny."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )

    assert profil.jpk_kwartalny(conn, "2026-12", _OD_DZIALALNOSCI) is True
    assert profil.jpk_kwartalny(conn, "2027-02", _OD_DZIALALNOSCI) is False


def test_powrot_na_miesieczne_po_dwoch_kwartalach_odmawia(conn):
    """Kwartalna od 1.01.2026 i powrót na miesięczne od 1.07.2026, czyli po 2 kwartałach: art. 99 ust. 4 ustawy
    o VAT nie pozwala. Profil zostaje kwartalny, bez nowego wiersza."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    with pytest.raises(NieprawidloweDaneError, match="najwcześniej od 2027-01-01"):
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 7, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
        )
    assert [p.czestotliwosc_jpk for p in profil.lista(conn)] == ["kwartalna"]


def test_powrot_po_dwoch_kwartalach_dobrowolnie_odmawia_z_wskazowka(conn):
    """Kwartalna od 1.01.2026, powrót od 1.07.2026 z podstawą „dobrowolny”. Art. 99 ust. 4 ustawy o VAT wymaga
    4 kwartałów (Q1–Q2 2026 to 2), więc odmowa. Profil zostaje kwartalny, bez nowego wiersza."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    with pytest.raises(NieprawidloweDaneError, match="najwcześniej od 2027-01-01.*Dobrowolny powrót"):
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 7, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
            podstawa_przejscia="dobrowolny",
        )
    assert [p.czestotliwosc_jpk for p in profil.lista(conn)] == ["kwartalna"]


@pytest.mark.parametrize("podstawa", ["prog_zal15", "import_33a", "brak_terminala", "limit_sprzedazy"])
def test_powrot_po_dwoch_kwartalach_z_podstawa_obowiazkowa_przechodzi(conn, podstawa):
    """Ten sam powrót od 1.07.2026 (2 kwartały) z podstawą obowiązkową wchodzi: ust. 3c–3e i 5 nakazują
    przejście od pierwszego miesiąca wskazanego kwartału i nie zależy od liczby kwartałów. Lipiec 2026 ma
    profil miesięczny, czerwiec nadal kwartalny (zamknięty dniem 30.06)."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        podstawa_przejscia=podstawa,
    )

    assert [p.czestotliwosc_jpk for p in profil.lista(conn)] == ["miesieczna", "kwartalna"]
    assert profil.jpk_kwartalny(conn, "2026-06", _OD_DZIALALNOSCI) is True
    assert profil.jpk_kwartalny(conn, "2026-08", _OD_DZIALALNOSCI) is False


def test_powrot_po_czterech_kwartalach_dobrowolnie_przechodzi(conn):
    """Kwartalna od 1.01.2026 obejmuje Q1–Q4 2026, więc dobrowolny powrót od 1.01.2027 jest dozwolony (ust. 4).
    Podstawa zapisana jako dobrowolna nie blokuje zmiany."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        podstawa_przejscia="dobrowolny",
    )

    assert [p.czestotliwosc_jpk for p in profil.lista(conn)] == ["miesieczna", "kwartalna"]


def test_rezygnacja_z_metody_kasowej_nie_podlega_ust_4(conn):
    """Kwartalna od 1.01.2026 z metodą kasową (ust. 2), rezygnacja z 1.07.2026, czyli po 2 kwartałach. Ust. 4
    dotyczy tylko ust. 3, więc nie blokuje rezygnacji: miesięczna od 1.07.2026 wchodzi bez podstawy."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=True)

    profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        metoda_kasowa=False,
    )

    assert [p.czestotliwosc_jpk for p in profil.lista(conn)] == ["miesieczna", "kwartalna"]


def test_rezygnacja_z_kasowej_z_podstawa_dobrowolny_odmawia(conn):
    """Podstawa „dobrowolny” nie dotyczy podatnika z metodą kasową (ust. 2 nie ma ust. 4): odmowa, a profil bez zmian."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=True)

    with pytest.raises(NieprawidloweDaneError, match="nie dotyczy podatnika z metodą kasową"):
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 7, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
            metoda_kasowa=False,
            podstawa_przejscia="dobrowolny",
        )
    assert [p.czestotliwosc_jpk for p in profil.lista(conn)] == ["kwartalna"]


def test_podstawa_poza_powrotem_z_kwartalnych_odmawia(conn):
    """Miesięczna od 1.01.2026 zmieniona na miesięczną od 1.01.2027 nie jest powrotem z kwartalnych: podstawa
    przejścia jej nie ma i nie wolno jej zapisać w dzienniku."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="miesieczna")

    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko powrotu"):
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2027, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
            podstawa_przejscia="prog_zal15",
        )
    assert [p.czestotliwosc_jpk for p in profil.lista(conn)] == ["miesieczna"]


def test_zmiana_formy_w_srodku_roku_wskazuje_art_9a_ust_3_i_1_stycznia(conn):
    """Liniowy na skalę od 1.07.2026 jest odmawiany (art. 9a PIT). Komunikat ma wskazać wyjątek z ust. 3
    (utrata prawa w roku daje skalę od początku roku) i to, że program nie zmienia formy w trakcie roku.
    Profil zostaje bez zmian."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="liniowy", czestotliwosc_jpk="miesieczna")

    with pytest.raises(NieprawidloweDaneError, match="art. 9a ust. 3") as blad:
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 7, 1),
            forma_opodatkowania="skala",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
        )
    assert "od 1 stycznia tego roku" in str(blad.value)
    assert [p.forma_opodatkowania for p in profil.lista(conn)] == ["liniowy"]


@pytest.mark.parametrize("obowiazuje_od", [date(2026, 7, 1)])
def test_utrata_liniowego_przy_profilu_od_stycznia_wskazuje_popraw_profil(conn, obowiazuje_od):
    """Art. 9a ust. 3 PIT: utrata liniowego daje skalę od 1.01.2026, a profil liniowy zaczyna się właśnie wtedy.
    Zmiana formy od 1.07 w trakcie roku jest odmawiana, a odmowa nazywa `podatki profil popraw`. Profil zostaje bez zmian.
    Od 1.01 zmianę przyjmuje `zaplanuj-zmiane` jako korektę profilu zaczynającego się tego dnia (test w `test_podatki_profil.py`)."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="liniowy", czestotliwosc_jpk="miesieczna")

    with pytest.raises(NieprawidloweDaneError, match="`podatki profil popraw`"):
        _zaplanuj(conn, obowiazuje_od=obowiazuje_od, forma_opodatkowania="skala")

    assert [(p.forma_opodatkowania, p.obowiazuje_do) for p in profil.lista(conn)] == [("liniowy", None)]


def test_nieznana_podstawa_przejscia_odmawia(conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    with pytest.raises(NieprawidloweDaneError, match="Nieznana podstawa przejścia"):
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2027, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
            podstawa_przejscia="z_dupy",
        )


def test_jpk_kwartalny_dzien_bez_profilu_daje_none(conn):
    """Profil od 15.08 bez wcześniejszego: dni 1–14.08 nie mają profilu, więc
    metody nie da się rozstrzygnąć (`None`), nie zakłada się miesięcznej."""
    _zapisz(conn, obowiazuje_od=date(2026, 8, 15), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    assert profil.jpk_kwartalny(conn, "2026-08", _OD_DZIALALNOSCI) is None


def test_jpk_kwartalny_dzien_nieczynny_nie_dokleda_metody(conn):
    """Zwolniony dzień nie ma metody: nie zmienia wyniku. Zwolniony od 15.08 przy
    kwartalnej przed nim daje `True` (metoda z dni czynnych), a nie `None`."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 8, 14),
            czestotliwosc_jpk="kwartalna", metoda_kasowa=False)
    _zapisz(conn, obowiazuje_od=date(2026, 8, 15), status_vat="zwolniony",
            czestotliwosc_jpk="miesieczna")

    assert profil.jpk_kwartalny(conn, "2026-08", _OD_DZIALALNOSCI) is True


def test_okres_przed_dzialalnoscia_vat_nie_dotyczy_a_metody_nie_ma(tmp_path, conn):
    """Okres całkiem przed rozpoczęciem działalności (od 15.08): lipiec
    kończy się 31.07, więc podatnik jeszcze nie istniał —
    `jpk_dotyczy_okresu` daje `False` (VAT nie dotyczy), a `jpk_kwartalny`
    `None`. `dni_okresu` przycina pierwszy dzień do od_działalności, więc
    bez tej gałęzi para dni się odwraca (pierwszy po ostatnim) i czynny
    profil od 15.08 dawał dla lipca „czynny”, czyli metodę sprzed
    działalności. Miesiąc rejestracji obejmuje cały miesiąc (True)."""
    cfg = _cfg(tmp_path, status_vat="czynny")
    _zapisz(conn, obowiazuje_od=date(2026, 8, 15), status_vat="czynny",
            czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", date(2026, 8, 15)) is True
    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-07", date(2026, 8, 15)) is False
    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-06", date(2026, 8, 15)) is False
    assert profil.jpk_kwartalny(conn, "2026-07", date(2026, 8, 15)) is None

# --- czynny_w_okresie: granice okresu, pierwszy i ostatni dzień włącznie ---


def test_zaplanuj_zmiane_metody_kasowej_w_srodku_kwartalu_odmawia(conn):
    """Metoda kasowa „tak” od 15.05 przy kwartalnym profilu bez niej: art. 21 ust. 1 i 3 ustawy
    o VAT zmieniają metodę kasową od początku kwartału. Przed poprawką zmiana przechodziła,
    bo sprawdzano tylko częstotliwość JPK. Wynik wpisany: profil bez zmian."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    with pytest.raises(NieprawidloweDaneError, match="metody kasowej.*od pierwszego dnia kwartału"):
        _zaplanuj(conn, obowiazuje_od=date(2026, 5, 15), czestotliwosc_jpk="kwartalna", metoda_kasowa=True)
    assert [(p.metoda_kasowa, p.obowiazuje_do) for p in profil.lista(conn)] == [(False, None)]


def test_zaplanuj_zmiane_metody_kasowej_od_poczatku_kwartalu_przechodzi(conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    _zaplanuj(conn, obowiazuje_od=date(2026, 7, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=True)

    assert [p.metoda_kasowa for p in profil.lista(conn)] == [True, False]


def test_zapisz_po_zamknietym_profilu_pilnuje_granicy_kwartalu(conn):
    """`zapisz` z datami nie omija granicy: następny profil od 15.05 zmienia częstotliwość
    kwartalna→miesięczna w środku kwartału, więc odmowa. Ten sam zapis od 1.07 przechodzi."""
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 5, 14),
            czestotliwosc_jpk="kwartalna", metoda_kasowa=False)

    with pytest.raises(NieprawidloweDaneError, match="od pierwszego dnia kwartału"):
        _zapisz(conn, obowiazuje_od=date(2026, 5, 15), czestotliwosc_jpk="miesieczna")
    _zapisz(conn, obowiazuje_od=date(2026, 7, 1), czestotliwosc_jpk="miesieczna")
    assert [p.obowiazuje_od for p in profil.lista(conn)] == [date(2026, 7, 1), date(2026, 1, 1)]


def _zaplanuj(conn, **nadpisz):
    pola = dict(
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    return profil.zaplanuj_zmiane(conn, **pola)


def test_rejestracja_31_dnia_miesiaca_daje_czynnosc_w_tym_miesiacu(tmp_path, conn):
    """Rejestracja 31 października: październik był czynny w swój ostatni dzień,
    więc okres go zawiera. Bez ostatniego dnia październik byłby bez VAT."""
    cfg = _cfg(tmp_path)
    _zapisz(conn, obowiazuje_od=date(2026, 10, 1), status_vat="niezarejestrowany")
    _zaplanuj(conn, obowiazuje_od=date(2026, 10, 31), status_vat="czynny")

    caly_pazdziernik = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 10, 1), ostatni_dzien=date(2026, 10, 31),
        od_dzialalnosci=date(2026, 1, 1),
    )
    do_30_pazdziernika = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 10, 1), ostatni_dzien=date(2026, 10, 30),
        od_dzialalnosci=date(2026, 1, 1),
    )

    assert caly_pazdziernik is True
    assert do_30_pazdziernika is False


def test_wyrejestrowanie_1_dnia_miesiaca_zostawia_czynnosc_poprzedniego(tmp_path, conn):
    """Wyrejestrowanie od 1 listopada: październik (do 31 października) był
    czynny, listopad już nie."""
    cfg = _cfg(tmp_path)
    _zapisz(conn, obowiazuje_od=date(2026, 10, 1), status_vat="czynny")
    _zaplanuj(conn, obowiazuje_od=date(2026, 11, 1), status_vat="niezarejestrowany")

    pazdziernik = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 10, 1), ostatni_dzien=date(2026, 10, 31),
        od_dzialalnosci=date(2026, 1, 1),
    )
    listopad = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 11, 1), ostatni_dzien=date(2026, 11, 30),
        od_dzialalnosci=date(2026, 1, 1),
    )

    assert pazdziernik is True
    assert listopad is False


def test_czynny_tylko_pierwszego_dnia_okresu_liczy_sie_w_okresie(tmp_path, conn):
    """Czynny wyłącznie 1 października (wyrejestrowanie od 2 października).
    Okres od 1 do 31 października ma pozycję VAT dzięki pierwszemu dniowi; okres
    od 2 do 31 października już nie. Pominięcie pierwszego dnia przechodzi test
    tylko wtedy, gdy któryś z dni objętych pętlą pozostaje czynny."""
    cfg = _cfg(tmp_path)
    _zapisz(conn, obowiazuje_od=date(2026, 10, 1), status_vat="czynny")
    _zaplanuj(conn, obowiazuje_od=date(2026, 10, 2), status_vat="niezarejestrowany")

    od_pierwszego = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 10, 1), ostatni_dzien=date(2026, 10, 31),
        od_dzialalnosci=date(2026, 1, 1),
    )
    od_drugiego = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 10, 2), ostatni_dzien=date(2026, 10, 31),
        od_dzialalnosci=date(2026, 1, 1),
    )

    assert od_pierwszego is True
    assert od_drugiego is False


@pytest.mark.parametrize("status_w_configu, oczekiwany", [("czynny", True), ("niezarejestrowany", False)])
def test_okres_przed_pierwszym_profilem_liczy_status_z_configu(tmp_path, conn, status_w_configu, oczekiwany):
    """Profil zaczyna się 1 października, sierpień nie ma profilu. Dni bez profilu
    dostają status z `config.toml`, a nie z profilu."""
    cfg = _cfg(tmp_path, status_vat=status_w_configu)
    _zapisz(conn, obowiazuje_od=date(2026, 10, 1), status_vat="niezarejestrowany")

    czynny = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 8, 1), ostatni_dzien=date(2026, 8, 31),
        od_dzialalnosci=date(2026, 1, 1),
    )

    assert czynny is oczekiwany


def test_przypadek_z_kontroli_czynny_wtrakcie_okresu_ma_jedna_odpowiedz(tmp_path, conn):
    """Przypadek z KONTROLA-podsumowanie-miesiaca-4 (MEDIUM): firma czynna
    tylko 5.10 do 20.10 (`zaplanuj_zmiane` dwa razy). Oba miejsca na jednym
    predykacie dostają tę samą odpowiedź `True` — wcześniejszy rozjazd
    (`czynny_w_okresie` True, `jpk_dotyczy_okresu` False) nie wraca."""
    cfg = _cfg(tmp_path, status_vat="niezarejestrowany")
    _zapisz(conn, obowiazuje_od=date(2026, 10, 5), status_vat="czynny")
    _zaplanuj(conn, obowiazuje_od=date(2026, 10, 21), status_vat="niezarejestrowany")

    czynny = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 10, 1), ostatni_dzien=date(2026, 10, 31),
        od_dzialalnosci=date(2026, 1, 1),
    )

    assert czynny is True
    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-10", date(2026, 1, 1)) is True


def test_okres_mieszany_bez_dnia_czynnego_daje_none(tmp_path, conn):
    """Okres mieszany (część dni przed pierwszym profilem, część z profilem
    nieczynnym) i żaden dzień czynny: `None` — program nie dokłada do dni,
    które profil już opisuje, statusu z configu „na dziś" (tri-stan)."""
    cfg = _cfg(tmp_path, status_vat="czynny")
    _zapisz(conn, obowiazuje_od=date(2026, 8, 15), status_vat="niezarejestrowany")

    czynny = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 8, 1), ostatni_dzien=date(2026, 8, 31),
        od_dzialalnosci=date(2026, 1, 1),
    )

    assert czynny is None
    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", date(2026, 1, 1)) is None


def test_miesiac_startu_nie_czyta_configu_przed_rozpoczeciem(tmp_path, conn):
    """Miesiąc startu (LOW 1 tej samej kontroli): profil od rozpoczęcia mówi
    „niezarejestrowany", a config jeszcze „czynny" — dni przed rozpoczęciem
    działalności nie czytają configu, więc sierpień nie dostaje VAT-u z
    configu, choć bez przycięcia pierwszego dnia dostawał."""
    cfg = _cfg(tmp_path, status_vat="czynny")
    _zapisz(conn, obowiazuje_od=date(2026, 8, 15), status_vat="niezarejestrowany")

    czynny = profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 8, 1), ostatni_dzien=date(2026, 8, 31),
        od_dzialalnosci=date(2026, 8, 15),
    )

    assert czynny is False
    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", date(2026, 8, 15)) is False
    # Lipiec — cały okres sprzed działalności.
    assert profil.czynny_w_okresie(
        cfg, conn, pierwszy_dzien=date(2026, 7, 1), ostatni_dzien=date(2026, 7, 31),
        od_dzialalnosci=date(2026, 8, 15),
    ) is False


def test_jpk_v7k_marzec_z_deklaracja_gdy_kwartal_byl_czynny_a_marzec_nie(tmp_path, conn):
    """Kwartalny czynny od 1.01, niezarejestrowany od 1.02 (art. 99 ust. 2 i 3 ustawy o VAT).
    Deklaracja za I kwartał składa się w marcu, więc JPK za marzec się należy, mimo że w marcu
    podatnik nie był czynny. Styczeń ma JPK, bo był czynny; luty nie ma, bo nie był czynny i nie jest
    3. miesiącem kwartału. Przed poprawką marzec dawał `False` i deklaracja kwartalna nie powstawała."""
    cfg = _cfg(tmp_path, status_vat="niezarejestrowany")
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)
    _zaplanuj(
        conn,
        obowiazuje_od=date(2026, 2, 1),
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="kwartalna",
    )

    assert profil.jpk_kwartalny(conn, "2026-03", _OD_DZIALALNOSCI) is True
    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-01", _OD_DZIALALNOSCI) is True
    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-02", _OD_DZIALALNOSCI) is False
    assert profil.jpk_dotyczy_okresu(cfg, conn, "2026-03", _OD_DZIALALNOSCI) is True
