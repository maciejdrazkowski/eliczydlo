"""Wpłata na PFRON (art. 21 ust. 1 i 2 ustawy o rehabilitacji) i odpis na ZFŚS (art. 3, 5 i 6 ustawy o ZFŚS).

Oczekiwane kwoty liczone ręcznie z przepisu i z komunikatów GUS w M.P. (poz. 194, 457, 779, 1122 i 232 z 2026 r.).
Przypadki z planu: 30 etatów z jednym niepełnosprawnym (wpłata za 0,8 etatu), 24 etaty (brak obowiązku),
50 etatów (odpis), 49 etatów (brak obowiązku ZFŚS)."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import pfron as place_pfron
from eliczydlo.place import zfss as place_zfss
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from tests.stare_fikstury import oznacz_podmiot
from tests.test_zus_kedu_platnika import _cfg, _pesel_nr

#: Wpłata PFRON za grudzień 2026: III kwartał 2026 (M.P. 2026 poz. 1122) od 1.12.2026 r.
DZIEN_GRUDNIA = date(2026, 12, 1)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _pracownik(
    cfg, conn, kontekst, nr: int, *, wymiar: str = "1/1", od: str = "2026-01-01", do: str | None = None
) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        **{
            "imie": f"Pracownik{nr}",
            "nazwisko": "Testowy",
            "pesel": _pesel_nr(nr),
            "rodzaj": "umowa_o_prace",
            "obowiazuje_od_tekst": od,
            "obowiazuje_do_tekst": do,
            "wynagradzany": True,
            "kod_tytulu": "011000",
            "kup": "podstawowe",
            "pit2": False,
            "ppk": "nie_uczestniczy",
            "dobrowolne_chorobowe": False,
            "wymiar_etatu": wymiar,
        },
    )


def _zatrudnij(cfg, conn, kontekst, liczba: int) -> None:
    for nr in range(1, liczba + 1):
        _pracownik(cfg, conn, kontekst, nr)


# --- PFRON: liczby z przepisu, bez bazy -------------------------------------


def test_pfron_30_etatow_1_niepelnosprawny_wplata_za_0_8_etatu():
    """30 x 6 % = 1,8 etatu; 1,8 - 1 = 0,8 brakującego etatu. 9317,01 x 40,65 % x 0,8 = 3029,89 zł, a wpłata
    należna jest w pełnych złotych (art. 63 § 1 OP przez art. 49 ust. 1 ustawy o rehabilitacji): 3030 zł.
    (9317,01 x 0,4065 = 3787,36; x 0,8 = 3029,89)."""
    wynik = place_pfron.oblicz(
        okres="2026-12",
        etaty_zatrudnienia=Decimal("30"),
        etaty_niepelnosprawnych=Decimal("1"),
        dzien=DZIEN_GRUDNIA,
    )
    assert wynik.obowiazek is True
    assert wynik.brakujace_etaty == Decimal("0.80")
    assert wynik.kwota == Decimal("3030")


def test_pfron_etaty_z_ulamkiem_zaokraglone_do_dwoch_miejsc_i_zlotych():
    """30 etatów i umowa 1/1 od 31.12 to przeciętnie 30 + 1/31 = 931/31 = 30,0322... etatu. DEK-I-0 wykazuje
    etaty w dwóch miejscach po przecinku (30,03), więc brakuje 0,06 x 30,03 - 1 = 0,8018, czyli 0,80 etatu.
    Wpłata 9317,01 x 0,4065 x 0,80 = 3029,89, po zaokrągleniu 3030 zł. Bez zaokrąglenia wychodzi 3037,22."""
    wynik = place_pfron.oblicz(
        okres="2026-12",
        etaty_zatrudnienia=Decimal(931) / Decimal(31),
        etaty_niepelnosprawnych=Decimal("1"),
        dzien=DZIEN_GRUDNIA,
    )
    assert wynik.etaty_zatrudnienia == Decimal("30.03")
    assert wynik.brakujace_etaty == Decimal("0.80")
    assert wynik.kwota == Decimal("3030")


def test_pfron_wplata_zawsze_niesie_zastrzezenie_o_obnizeniach():
    """Program nie zna rodzaju jednostki ani certyfikatu. 30 etatów, 1 osoba z orzeczeniem: 0,8 etatu, wpłata 3030 zł
    jak wyżej. Żłobek niepubliczny ma wskaźnik 2 % (art. 21 ust. 2b): 2 % z 30 to 0,6 etatu, więc jedna osoba
    z orzeczeniem wystarcza i wpłaty nie ma. Kwota zostaje, ale z zastrzeżeniem o obniżeniach, których program nie uwzględnia."""
    wynik = place_pfron.oblicz(
        okres="2026-12",
        etaty_zatrudnienia=Decimal("30"),
        etaty_niepelnosprawnych=Decimal("1"),
        dzien=DZIEN_GRUDNIA,
    )
    assert wynik.kwota == Decimal("3030")
    # Zastrzeżenie wymienia wskaźnik 2 % jednym zdaniem: „art. 21 ust. 2a i 2b” (`place/pfron.py`), więc szukamy tej formy.
    assert "art. 21 ust. 2a i 2b" in wynik.zastrzezenie
    assert "ust. 8" in wynik.zastrzezenie
    assert "art. 22" in wynik.zastrzezenie


def test_zfss_fundusz_z_mocy_prawa_ma_terminy_rat():
    """50 etatów: fundusz z mocy prawa (art. 3 ust. 1), raty z art. 6 ust. 2 wiążą, bez zastrzeżenia.
    7848,60 x 37,5 % x 50 = 147161,25 zł."""
    odpis = place_zfss.odpis(
        rok=2026,
        etaty_przecietne=Decimal("50"),
        etaty_na_1_stycznia=Decimal("50"),
        obowiazkowy=True,
        dobrowolny=False,
    )
    assert odpis.kwota == Decimal("147161.25")
    assert odpis.terminy_ustawowe is True
    assert odpis.zastrzezenie == ""


def test_zfss_na_wniosek_pracodawcy_ponizej_20_etatow_bez_terminow():
    """10 etatów, fundusz na wniosek pracodawcy: art. 3 ust. 3 i art. 6 ust. 2a wyłączają terminy rat.
    7848,60 x 37,5 % x 10 = 29432,25 zł. Przy 10 etatach związek nie tworzy funduszu, więc bez zastrzeżenia."""
    odpis = place_zfss.odpis(
        rok=2026,
        etaty_przecietne=Decimal("10"),
        etaty_na_1_stycznia=Decimal("10"),
        obowiazkowy=False,
        dobrowolny=True,
    )
    assert odpis.kwota == Decimal("29432.25")
    assert odpis.terminy_ustawowe is False
    assert odpis.zastrzezenie == ""


def test_zfss_na_wniosek_20_do_49_etatow_ostrzega_o_wniosku_zwiazku():
    """30 etatów na wniosek pracodawcy: program nie wie, czy wniosek złożył związek (art. 3 ust. 1c), a wtedy
    terminy z art. 6 ust. 2 wiążą. Kwota 7848,60 x 37,5 % x 30 = 88296,75 zł, bez pozycji terminowej."""
    odpis = place_zfss.odpis(
        rok=2026,
        etaty_przecietne=Decimal("30"),
        etaty_na_1_stycznia=Decimal("30"),
        obowiazkowy=False,
        dobrowolny=True,
    )
    assert odpis.kwota == Decimal("88296.75")
    assert odpis.terminy_ustawowe is False
    assert "art. 3 ust. 1c" in odpis.zastrzezenie


def test_pfron_24_etaty_brak_obowiazku():
    wynik = place_pfron.oblicz(
        okres="2026-12",
        etaty_zatrudnienia=Decimal("24"),
        etaty_niepelnosprawnych=Decimal("0"),
        dzien=DZIEN_GRUDNIA,
    )
    assert wynik.obowiazek is False
    assert wynik.kwota == Decimal("0.00")
    assert "25" in wynik.powod_braku


def test_pfron_wskaznik_6_procent_zwalnia_z_wplaty():
    """30 etatów, 2 niepełnosprawne: 2 >= 1,8, więc wskaźnik jest co najmniej 6 % i wpłaty nie ma (art. 21 ust. 2)."""
    wynik = place_pfron.oblicz(
        okres="2026-12",
        etaty_zatrudnienia=Decimal("30"),
        etaty_niepelnosprawnych=Decimal("2"),
        dzien=DZIEN_GRUDNIA,
    )
    assert wynik.obowiazek is False
    assert wynik.kwota == Decimal("0.00")


def test_pfron_bez_kwartalnego_komunikatu_odmawia():
    """Kwiecień 2027 r.: komunikat za IV kwartał 2026 r. jeszcze nie wszedł. Program nie zgaduje kwoty."""
    with pytest.raises(PodatkiError):
        place_pfron.oblicz(
            okres="2027-04",
            etaty_zatrudnienia=Decimal("30"),
            etaty_niepelnosprawnych=Decimal("0"),
            dzien=date(2027, 4, 1),
        )


# --- ZFŚS: liczby z przepisu, bez bazy --------------------------------------


def test_zfss_obowiazek_od_50_etatow_na_1_stycznia():
    assert place_zfss.obowiazek(Decimal("50"), dzien=date(2026, 1, 1)) is True
    assert place_zfss.obowiazek(Decimal("49"), dzien=date(2026, 1, 1)) is False


def test_zfss_odpis_2026_50_etatow_podstawa_z_polrocza():
    """Podstawa: wyższa z 7770,04 (rok 2025) i 7848,60 (II półrocze 2025). 37,5 % x 7848,60 = 2943,225 zł
    na etat, x 50 = 147161,25 zł. Pierwsza rata 75 %: 110370,94 zł (147161,25 x 0,75 = 110370,9375), reszta 36790,31 zł."""
    odpis = place_zfss.odpis(
        rok=2026, etaty_przecietne=Decimal("50"), etaty_na_1_stycznia=Decimal("50"), obowiazkowy=True, dobrowolny=False
    )
    assert odpis.podstawa == Decimal("7848.60")
    assert odpis.kwota == Decimal("147161.25")
    assert odpis.pierwsza_rata == Decimal("110370.94")
    assert odpis.druga_rata == Decimal("36790.31")


def test_zfss_pierwsza_rata_zaokraglona_w_gore_druga_to_reszta():
    """Ręcznie: 7848,60 x 37,5 % = 2943,225 zł na etat, x 54 = 158934,15 zł. Pierwsza rata 75 %: 158934,15 x 0,75 =
    119200,6125, w górę do grosza 119200,62 zł (połówka w górę dałaby 119200,61, czyli poniżej minimum z art. 6 ust. 2).
    Reszta: 158934,15 - 119200,62 = 39733,53 zł."""
    odpis = place_zfss.odpis(
        rok=2026, etaty_przecietne=Decimal("54"), etaty_na_1_stycznia=Decimal("54"), obowiazkowy=True, dobrowolny=False
    )
    assert odpis.kwota == Decimal("158934.15")
    assert odpis.pierwsza_rata == Decimal("119200.62")
    assert odpis.druga_rata == Decimal("39733.53")
    assert odpis.pierwsza_rata + odpis.druga_rata == odpis.kwota


def test_zfss_49_etatow_bez_wyboru_brak_odpisu():
    odpis = place_zfss.odpis(
        rok=2026, etaty_przecietne=Decimal("49"), etaty_na_1_stycznia=Decimal("49"), obowiazkowy=False, dobrowolny=False
    )
    assert odpis.kwota == Decimal("0.00")
    assert odpis.podstawa is None
    assert "art. 3 ust. 1" in odpis.powod_braku


def test_zfss_49_etatow_na_wniosek_liczy_odpis():
    odpis = place_zfss.odpis(
        rok=2026, etaty_przecietne=Decimal("49"), etaty_na_1_stycznia=Decimal("49"), obowiazkowy=False, dobrowolny=True
    )
    assert odpis.kwota == (Decimal("7848.60") * Decimal("0.375") * Decimal("49")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def test_zfss_odpis_2027_bez_obwieszczenia_odmawia():
    """Przypadek 50 etatów na 1.01.2027: podstawa za 2026 r. dopiero z obwieszczenia GUS w 2027 r. Brak = odmowa."""
    with pytest.raises(PodatkiError):
        place_zfss.odpis(rok=2027, etaty_przecietne=Decimal("50"), etaty_na_1_stycznia=Decimal("50"), obowiazkowy=True, dobrowolny=False)


# --- kartoteka: zestawienia z etatów i znacznika ----------------------------


def test_zestawienie_pfron_30_etatow_z_kartoteki(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 30)
    uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=_pesel_nr(1),
        stopien_tekst="umiarkowany",
        od_tekst="2026-01-01",
        do_tekst=None,
        podstawa="orzeczenie testowe nr 1",
    )

    wynik = uslugi_place.zestawienie_pfron(conn, "2026-12", etaty_wylaczone="0", etaty_wylaczone_z_orzeczeniem=None)

    assert wynik.etaty_zatrudnienia == Decimal("30")
    assert wynik.etaty_niepelnosprawnych == Decimal("1")
    assert wynik.kwota == Decimal("3030")


def test_zestawienie_pfron_24_etaty_bez_obowiazku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    for nr in range(1, 25):
        _pracownik(cfg, conn, kontekst, nr)
    wynik = uslugi_place.zestawienie_pfron(conn, "2026-12", etaty_wylaczone="0", etaty_wylaczone_z_orzeczeniem=None)
    assert wynik.obowiazek is False


def test_pfron_od_progu_bez_liczby_wylaczen_pyta_zamiast_liczyc(tmp_path, conn, kontekst):
    """30 etatów to stan od progu 25. Bez liczby etatów osób wyłączonych (art. 21 ust. 5) program nie liczy wpłaty:
    odmawia z pytaniem. Pusta wartość z okna to brak danej, nie zero."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 30)
    for brak in (None, "", "   "):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.zestawienie_pfron(conn, "2026-12", etaty_wylaczone=brak, etaty_wylaczone_z_orzeczeniem=None)
        assert blad.value.kod == "place.pfron_wylaczenia"
        assert "art. 21 ust. 5" in str(blad.value)


def test_pfron_wylaczone_etaty_obnizaja_stan_pod_prog(tmp_path, conn, kontekst):
    """26 etatów, z tego 2 wyłączone za grudzień (urlop bezpłatny): do wskaźnika 26 − 2 = 24, poniżej progu 25,
    więc obowiązku nie ma. Bez wyłączenia 26 etatów daje obowiązek: brakuje 6 % z 26 = 1,56 etatu, bez
    niepełnosprawnych. Przecinek w liczbie jest dozwolony."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 26)

    po_wylaczeniu = uslugi_place.zestawienie_pfron(conn, "2026-12", etaty_wylaczone="2", etaty_wylaczone_z_orzeczeniem=None)
    assert po_wylaczeniu.etaty_zatrudnienia == Decimal("26")
    assert po_wylaczeniu.wylaczone_etaty == Decimal("2")
    assert po_wylaczeniu.obowiazek is False

    bez_wylaczen = uslugi_place.zestawienie_pfron(conn, "2026-12", etaty_wylaczone="0,0", etaty_wylaczone_z_orzeczeniem=None)
    assert bez_wylaczen.obowiazek is True
    assert bez_wylaczen.brakujace_etaty == Decimal("1.56")


def test_pfron_wylaczone_etaty_poza_zakresem_to_odmowa(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 26)
    for zle in ("-1", "27", "dwa", "NaN"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.zestawienie_pfron(conn, "2026-12", etaty_wylaczone=zle, etaty_wylaczone_z_orzeczeniem=None)
        assert blad.value.kod == "place.pfron_wylaczenia"


def test_pfron_osoby_z_orzeczeniem_wychodza_z_licznika_recznie(tmp_path, conn, kontekst):
    """31 etatów w grudniu; dwie osoby z orzeczeniem (nr 1 i 2). Za grudzień wyłączono 2 etaty: osobę z orzeczeniem
    na urlopie bezpłatnym przez cały miesiąc (1) i pełnosprawną na wychowawczym (1). Z wyłączonych z orzeczeniem: 1.
    Ręcznie: stan 31 - 2 = 29, do wskaźnika 29 x 6 % = 1,74; licznik niepełnosprawnych 2 - 1 = 1, brakuje 0,74;
    wpłata 9317,01 x 40,65 % = 3787,364565, x 0,74 = 2802,649778, czyli 2802,65 zł, po zaokrągleniu do pełnych złotych 2803 zł. Gdyby obie osoby z orzeczeniem
    zostały w liczniku, 2 >= 1,74 i wpłaty by nie było: to właśnie ten przypadek, który podział naprawia."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 31)
    for nr in (1, 2):
        uslugi_place.zapisz_znacznik_niepelnosprawnosci(
            cfg,
            conn,
            kontekst=kontekst,
            pesel_tekst=_pesel_nr(nr),
            stopien_tekst="umiarkowany",
            od_tekst="2026-01-01",
            do_tekst=None,
            podstawa=f"orzeczenie testowe nr {nr}",
        )

    wynik = uslugi_place.zestawienie_pfron(
        conn, "2026-12", etaty_wylaczone="2", etaty_wylaczone_z_orzeczeniem="1"
    )

    assert wynik.etaty_zatrudnienia == Decimal("31")
    assert wynik.wylaczone_etaty == Decimal("2")
    assert wynik.wylaczone_z_orzeczeniem == Decimal("1")
    assert wynik.obowiazek is True
    assert wynik.brakujace_etaty == Decimal("0.74")
    assert wynik.kwota == Decimal("2803")


def test_pfron_wylaczenia_bez_liczby_osob_z_orzeczeniem_pytaja(tmp_path, conn, kontekst):
    """Wyłączono etaty, a nie wiadomo, ile z nich to osoby z orzeczeniem: odmowa z pytaniem, nie zero."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 31)
    for brak in (None, "", "  "):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.zestawienie_pfron(
                conn, "2026-12", etaty_wylaczone="2", etaty_wylaczone_z_orzeczeniem=brak
            )
        assert blad.value.kod == "place.pfron_wylaczenia"
        assert "z orzeczeniem" in str(blad.value)


def test_pfron_osob_z_orzeczeniem_nie_wiecej_niz_wylaczonych_ani_niepelnosprawnych(tmp_path, conn, kontekst):
    """Z orzeczeniem nie może być więcej niż wyłączonych (3 > 2) ani niż osób niepełnosprawnych w stanie
    (2 > 1, bo jedna osoba z orzeczeniem w grudniu)."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 31)
    uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=_pesel_nr(1),
        stopien_tekst="umiarkowany",
        od_tekst="2026-01-01",
        do_tekst=None,
        podstawa="orzeczenie testowe nr 1",
    )
    for zle in ("3", "2"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.zestawienie_pfron(
                conn, "2026-12", etaty_wylaczone="2", etaty_wylaczone_z_orzeczeniem=zle
            )
        assert blad.value.kod == "place.pfron_wylaczenia"


def test_zestawienie_zfss_50_etatow_2026(tmp_path, conn, kontekst):
    """50 etatów od 1.01.2026 bez zmian: każdy miesiąc ma 50, więc suma 12 miesięcy / 12 to 50."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)

    wynik = uslugi_place.zestawienie_zfss(conn, 2026, dzisiaj=date(2026, 3, 10))

    assert wynik.etaty_na_1_stycznia == Decimal("50")
    assert wynik.etaty_przecietne == Decimal("50")
    assert wynik.odpis.kwota == Decimal("147161.25")
    assert wynik.odpis.pierwsza_rata == Decimal("110370.94")


def test_zestawienie_zfss_srednia_z_12_miesiecy_po_zmianie_zalogi(tmp_path, conn, kontekst):
    """50 etatów od 1.01.2026 i 20 od 2.07.2026; 22.12.2026. Miesiące do listopada są zakończone, grudzień idzie
    ze stanu dziś (70). Lipiec: 50 + 20 × 30/31 = 69,35. Suma: 6 × 50 + 69,35 + 5 × 70 = 719,35, przeciętna
    719,35 / 12 = 59,95 (dokładnie 5575/93). Odpis: 7848,60 × 37,5 % × 5575/93 = 176435,26 zł. Przeciętna z pierwszych
    dni miesięcy (50 do lipca, potem 70) dałaby 700 / 12 = 58,33 i zaniżony odpis."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)
    for nr in range(51, 71):
        _pracownik(cfg, conn, kontekst, nr, od="2026-07-02")

    wynik = uslugi_place.zestawienie_zfss(conn, 2026, dzisiaj=date(2026, 12, 22))

    assert wynik.etaty_na_1_stycznia == Decimal("50")
    assert wynik.etaty_przecietne.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("59.95")
    assert wynik.odpis.kwota == Decimal("176435.26")
    assert wynik.planowana is True


def test_zestawienie_zfss_2027_odmawia_bez_obwieszczenia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)
    with pytest.raises(PodatkiError):
        uslugi_place.zestawienie_zfss(conn, 2027, dzisiaj=date(2027, 1, 15))


def test_zestawienie_zfss_49_etatow_bez_wyboru_brak_odpisu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 49)
    wynik = uslugi_place.zestawienie_zfss(conn, 2026, dzisiaj=date(2026, 3, 10))
    assert wynik.odpis.kwota == Decimal("0.00")


def test_zestawienie_zfss_49_etatow_z_wyborem_na_wniosek(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 49)
    uslugi_place.ustaw_zfss_dobrowolny(cfg, conn, kontekst=kontekst, wlaczony=True)
    wynik = uslugi_place.zestawienie_zfss(conn, 2026, dzisiaj=date(2026, 3, 10))
    assert wynik.odpis.kwota == (Decimal("7848.60") * Decimal("0.375") * Decimal("49")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def test_znacznik_bez_podstawy_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    with pytest.raises(NieprawidloweDaneError, match="podstawę"):
        uslugi_place.zapisz_znacznik_niepelnosprawnosci(
            cfg,
            conn,
            kontekst=kontekst,
            pesel_tekst=_pesel_nr(1),
            stopien_tekst="lekki",
            od_tekst="2026-01-01",
            do_tekst=None,
            podstawa="  ",
        )
    assert conn.execute("SELECT COUNT(*) FROM znacznik_niepelnosprawnosci").fetchone()[0] == 0


def test_znacznik_nakladajacy_sie_okna_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=_pesel_nr(1),
        stopien_tekst="lekki",
        od_tekst="2026-01-01",
        do_tekst="2026-06-30",
        podstawa="orzeczenie 1",
    )
    with pytest.raises(NieprawidloweDaneError, match="nachodzi"):
        uslugi_place.zapisz_znacznik_niepelnosprawnosci(
            cfg,
            conn,
            kontekst=kontekst,
            pesel_tekst=_pesel_nr(1),
            stopien_tekst="znaczny",
            od_tekst="2026-06-01",
            do_tekst=None,
            podstawa="orzeczenie 2",
        )


def test_znacznik_zapisuje_wpis_do_dziennika(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=_pesel_nr(1),
        stopien_tekst="znaczny",
        od_tekst="2026-01-01",
        do_tekst=None,
        podstawa="orzeczenie testowe",
    )
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'znacznik_niepelnosprawnosci_zapisany'"
    ).fetchone()[0]
    assert wpisy == 1


# --- skrzynka: pozycje wpłat z kwotą albo z odmową -------------------------


def test_skrzynka_pfron_od_progu_pyta_o_wylaczenia_zamiast_kwoty(tmp_path, conn, kontekst):
    """Termin 20.12.2026 wypada w niedzielę, więc wpłata za listopad przypada na 21.12.2026. Stan 30 etatów sięga
    progu, a bez liczby etatów wyłączonych (art. 21 ust. 5) Skrzynka nie podaje kwoty: pozycja zablokowana z pytaniem.
    Dotąd kwota 3002,61 zł liczyła się bez wyłączeń, więc nie było w niej pytania."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 30)
    uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=_pesel_nr(1),
        stopien_tekst="umiarkowany",
        od_tekst="2026-01-01",
        do_tekst=None,
        podstawa="orzeczenie testowe nr 1",
    )

    pozycje = uslugi_skrzynka._pozycje_wplat_placowych(conn, date(2026, 12, 10))

    pfron = [p for p in pozycje if p.identyfikator.startswith("placowe:pfron:")]
    assert len(pfron) == 1
    assert pfron[0].identyfikator == "placowe:pfron:2026-11"
    assert pfron[0].termin == date(2026, 12, 21)
    assert pfron[0].kategoria == "Zablokowane"
    assert "art. 21 ust. 5" in pfron[0].zdanie
    assert "3002" not in pfron[0].tytul + pfron[0].zdanie


def test_skrzynka_brak_pozycji_pfron_przy_24_etatach(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    for nr in range(1, 25):
        _pracownik(cfg, conn, kontekst, nr)
    pozycje = uslugi_skrzynka._pozycje_wplat_placowych(conn, date(2026, 12, 10))
    assert not [p for p in pozycje if p.identyfikator.startswith("placowe:pfron:")]


def test_skrzynka_zfss_po_30_wrzesnia_pokazuje_korekte_planowanej_kwoty(tmp_path, conn, kontekst):
    """Po 30.09 obie raty minęły, ale kwota z planu wymaga korekty w końcu roku: jedna pozycja z terminem 31.12."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)
    pozycje = uslugi_skrzynka._pozycje_wplat_placowych(conn, date(2026, 12, 10))
    korekty = [p for p in pozycje if p.identyfikator == "placowe:zfss:2026:korekta"]
    assert [p.termin for p in korekty] == [date(2026, 12, 31)]
    assert [p.kategoria for p in korekty] == ["Terminy"]
    assert "147161.25" in korekty[0].tytul
    assert not [p for p in pozycje if p.identyfikator.startswith("placowe:zfss:2026:20")]


def test_skrzynka_zfss_korekta_konczy_sie_z_rokiem_i_mowi_o_koncu_roku(tmp_path, conn, kontekst):
    """Korekta planowanego odpisu za 2026 r. jest do 31.12.2026 r. włącznie, a 1.01.2027 r. znika, bo termin minął. Zdanie
    mówi „w końcu roku”, bo pozycja nie wskazuje działania po tym dniu, które znika razem z nią."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)

    w_roku = uslugi_skrzynka._pozycje_wplat_placowych(conn, date(2026, 12, 31))
    korekty = [p for p in w_roku if p.identyfikator == "placowe:zfss:2026:korekta"]
    assert [p.termin for p in korekty] == [date(2026, 12, 31)]
    assert "W końcu roku zapisz faktyczną" in korekty[0].zdanie
    assert "Po zakończeniu roku" not in korekty[0].zdanie

    po_roku = uslugi_skrzynka._pozycje_wplat_placowych(conn, date(2027, 1, 1))
    assert not [p for p in po_roku if p.identyfikator == "placowe:zfss:2026:korekta"]


def test_skrzynka_zfss_2027_pokazuje_odmowe_zamiast_kwoty(tmp_path, conn, kontekst):
    """50 etatów na 1.01.2027: obowiązek jest, ale podstawa za 2026 r. dopiero z obwieszczenia GUS w 2027 r.
    Obie raty (31.05 i 30.09) pokazują się jako zablokowane, bez wymyślonej kwoty."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)
    pozycje = uslugi_skrzynka._pozycje_wplat_placowych(conn, date(2027, 1, 15))
    zfss = sorted(
        (p for p in pozycje if p.identyfikator.startswith("placowe:zfss:")),
        key=lambda p: p.termin,
    )
    assert [p.termin for p in zfss] == [date(2027, 5, 31), date(2027, 9, 30)]
    assert all(p.kategoria == "Zablokowane" for p in zfss)
    assert all("2026" in p.zdanie for p in zfss)


def test_skrzynka_zfss_2026_dwie_raty_z_kwotami(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)
    pozycje = uslugi_skrzynka._pozycje_wplat_placowych(conn, date(2026, 3, 10))
    zfss = sorted(
        (p for p in pozycje if p.identyfikator.startswith("placowe:zfss:")),
        key=lambda p: p.termin,
    )
    # 31.05.2026 wypada w niedzielę: termin przesuwa się na poniedziałek 1.06 (reguła dni roboczych programu).
    assert [p.termin for p in zfss] == [date(2026, 6, 1), date(2026, 9, 30)]
    assert "110370.94" in zfss[0].tytul
    assert "36790.31" in zfss[1].tytul


# --- IFT-1R: wypłaty wspólników w roku i pozycja w skrzynce -----------------


def _odsetki(conn, *, wspolnik: str, kwota_grosze: int, data: str, pit_grosze: int) -> None:
    conn.execute(
        "INSERT INTO odsetki_wspolnika (wspolnik, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty) "
        "VALUES (?, ?, ?, ?, ?)",
        (wspolnik, kwota_grosze, data, pit_grosze, data),
    )


def test_wyplaty_wspolnikow_tylko_z_roku_po_dacie(tmp_path, conn):
    """Odsetki 10 000,00 zł z 2026 r. z podatkiem 19 % (1900,00 zł) wchodzą; wypłata z 2025 r. nie wchodzi."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _odsetki(conn, wspolnik="Jan Nierezydent", kwota_grosze=1000000, data="2026-03-10", pit_grosze=190000)
    _odsetki(conn, wspolnik="Stara wypłata", kwota_grosze=500000, data="2025-12-31", pit_grosze=95000)

    wyplaty = uslugi_dywidenda.wyplaty_wspolnikow(cfg, conn, 2026)

    assert [(w.rodzaj, w.wspolnik, str(w.kwota), str(w.pit)) for w in wyplaty] == [
        ("odsetki", "Jan Nierezydent", "10000", "1900")
    ]


def test_skrzynka_ift1r_w_lutym_po_roku_wyplat(tmp_path, conn):
    """Wypłata z 2026 r.; 28.02.2027 r. to niedziela, więc termin przesuwa się na 1.03.2027 (art. 12 § 5 OP).
    Pozycja w „Do decyzji”, bo program nie zna rezydencji odbiorcy."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _odsetki(conn, wspolnik="Jan Nierezydent", kwota_grosze=1000000, data="2026-03-10", pit_grosze=190000)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 2, 10))

    assert len(pozycje) == 1
    assert pozycje[0].identyfikator == "placowe:ift1r:2026:bez-rezydencji"
    assert pozycje[0].kategoria == "Do decyzji"
    assert pozycje[0].termin == date(2027, 3, 1)
    assert "10000" in pozycje[0].zdanie


def test_skrzynka_ift1r_po_terminie_zostaje_jako_pytanie(tmp_path, conn):
    """Odsetki 10 000,00 zł od 10.03.2026 r. bez rezydencji: termin 1.03.2027 r. Dnia 2.03.2027 r. termin minął wczoraj,
    a pytanie zostaje z etykietą po terminie, bo program nie wie, czy IFT-1R trzeba było złożyć."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _odsetki(conn, wspolnik="Jan Nierezydent", kwota_grosze=1000000, data="2026-03-10", pit_grosze=190000)
    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 2))
    assert [(p.identyfikator, p.kategoria, p.termin, p.termin_tekst) for p in pozycje] == [
        ("placowe:ift1r:2026:bez-rezydencji", "Do decyzji", date(2027, 3, 1), "Po terminie od wczoraj")
    ]


def test_skrzynka_ift1r_zlozony_nie_zdejmuje_pytania_o_rezydencje(tmp_path, conn, kontekst):
    """Złożony IFT-1R za 2026 nie zamyka pytania o wypłatę bez rezydencji: pytanie zdejmuje wpis rezydencji odbiorcy,
    a złożenie informacji dotyczy wszystkich odbiorców, nie jednego."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _odsetki(conn, wspolnik="Jan Nierezydent", kwota_grosze=1000000, data="2026-03-10", pit_grosze=190000)
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 2, 21))] == [
        "placowe:ift1r:2026:bez-rezydencji"
    ]

    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="inny", rodzaj="IFT-1R", okres="2026", zlozono="2027-02-20",
    )

    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 2, 21))] == [
        "placowe:ift1r:2026:bez-rezydencji"
    ]


def test_skrzynka_ift1r_bez_wyplat_brak_pozycji(tmp_path, conn):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    assert uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 2, 10)) == ()


def test_ift1r_jednoosobowa_dzialalnosc_odmawia_bez_pozycji(tmp_path, conn):
    """JDG nie ma wspólników, więc dywidendy i odsetki od pożyczki wspólnika jej nie dotyczą: usługa odmawia
    przed odczytem, tak jak przy zapisie dywidendy. Pozycje IFT JDG dają wypłaty z umów (art. 42 ust. 2 pkt 2 PIT
    dotyczy płatnika z art. 41 PIT, także JDG), a te testuje `test_rezydencja_ift.test_jdg_wpisuje_rezydencje...`."""
    cfg = _cfg(tmp_path, forma="jdg")
    _odsetki(conn, wspolnik="Jan Nierezydent", kwota_grosze=1000000, data="2026-03-10", pit_grosze=190000)
    assert uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 2, 10)) == ()
    with pytest.raises(NieprawidloweDaneError):
        uslugi_dywidenda.wyplaty_wspolnikow(cfg, conn, 2026)


def test_zfss_zero_etatow_z_wyborem_podaje_powod():
    """Przy zerowej przeciętnej liczbie etatów odpis wychodzi zero, ale z powodem, nie jako pusta kwota."""
    odpis = place_zfss.odpis(
        rok=2026, etaty_przecietne=Decimal("0"), etaty_na_1_stycznia=Decimal("0"), obowiazkowy=False, dobrowolny=True
    )
    assert odpis.kwota == Decimal("0.00")
    assert "zero" in odpis.powod_braku


# --- PFRON: przeciętny miesięczny stan, dzień po dniu ------------------------


def _umowa_w_okresie(cfg, conn, kontekst, nr: int, *, od: str, do: str | None) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie=f"Pracownik{nr}",
        nazwisko="Testowy",
        pesel=_pesel_nr(nr),
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst=od,
        obowiazuje_do_tekst=do,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )


def test_pfron_umowa_od_31_grudnia_liczy_sie_jeden_dzien(tmp_path, conn, kontekst):
    """24 pełne etaty przez cały grudzień i jedna umowa od 31.12: przeciętnie 24 + 1/31 = 24,03 etatu,
    poniżej progu 25, więc obowiązku nie ma. Dotąd miesiąc liczył się za cały, czyli 25 etatów i wpłata."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    for nr in range(1, 25):
        _pracownik(cfg, conn, kontekst, nr)
    _umowa_w_okresie(cfg, conn, kontekst, 25, od="2026-12-31", do=None)

    wynik = uslugi_place.zestawienie_pfron(conn, "2026-12", etaty_wylaczone="0", etaty_wylaczone_z_orzeczeniem=None)

    assert wynik.etaty_zatrudnienia == Decimal("24.03")  # 24 x 31 dni + 1 dzień, przez 31 dni: 24,032... zaokrąglone
    assert wynik.obowiazek is False


def test_pfron_dwie_kolejne_umowy_tej_samej_osoby_nie_dubluja_etatu(tmp_path, conn, kontekst):
    """20 etatów przez grudzień; jedna osoba ma umowę 1.12–15.12 i kolejną 16.12–31.12 (ta sama osoba, bez nakładania).
    Dni się nie nakładają, więc przeciętnie 20 + 15/31 + 16/31 = 21 etatów. Dotąd suma dawała 22."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    for nr in range(1, 21):
        _pracownik(cfg, conn, kontekst, nr)
    _umowa_w_okresie(cfg, conn, kontekst, 21, od="2026-12-01", do="2026-12-15")
    _umowa_w_okresie(cfg, conn, kontekst, 21, od="2026-12-16", do=None)
    assert place_kartoteka.etaty_w_okresie(conn, date(2026, 12, 1), date(2026, 12, 31)) == Decimal(21)


def test_pfron_znacznik_od_16_grudnia_liczy_16_dni(tmp_path, conn, kontekst):
    """Osoba z 1/1 przez cały grudzień i znacznik od 16.12 bez końca: w 16 dniach z 31 jest niepełnosprawna,
    więc przeciętnie 16/31 etatu. Dotąd znacznik liczył cały miesiąc (1 etat)."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=_pesel_nr(1),
        stopien_tekst="umiarkowany",
        od_tekst="2026-12-16",
        do_tekst=None,
        podstawa="orzeczenie testowe nr 2",
    )
    assert place_kartoteka.etaty_niepelnosprawnych_w_okresie(
        conn, date(2026, 12, 1), date(2026, 12, 31)
    ) == Decimal(16) / Decimal(31)


def _znacznik(cfg, conn, kontekst, *, od, do=None, stopien="lekki", podstawa="orzeczenie 1"):
    return uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=_pesel_nr(1),
        stopien_tekst=stopien,
        od_tekst=od,
        do_tekst=do,
        podstawa=podstawa,
    )


def test_znacznik_bez_konca_zamkniety_datą_pozwala_na_nowy_stopien(tmp_path, conn, kontekst):
    """Scenariusz z R116#1: stopień lekki od 2026-01-01 bez końca, potem orzeczenie umiarkowane od 2027-03-01.
    Sam nowy wpis odrzuca wyzwalacz nakładania. Po zamknięciu starego datą 2027-02-28 nowy wpis przechodzi,
    a stary ma koniec 2027-02-28 i wpis w dzienniku."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    stary = _znacznik(cfg, conn, kontekst, od="2026-01-01")
    with pytest.raises(NieprawidloweDaneError, match="nachodzi"):
        _znacznik(cfg, conn, kontekst, od="2027-03-01", stopien="umiarkowany", podstawa="orzeczenie 2")

    uslugi_place.zamknij_znacznik_niepelnosprawnosci(
        cfg, conn, kontekst=kontekst, znacznik_id=stary, do_tekst="2027-02-28"
    )
    _znacznik(cfg, conn, kontekst, od="2027-03-01", stopien="umiarkowany", podstawa="orzeczenie 2")

    assert conn.execute(
        "SELECT do FROM znacznik_niepelnosprawnosci WHERE id = ?", (stary,)
    ).fetchone()[0] == "2027-02-28"
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'znacznik_niepelnosprawnosci_zamkniety'"
    ).fetchone()[0] == 1


def test_zamkniecie_odmawia_gdy_koniec_przed_poczatkiem_albo_koniec_juz_jest(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    z_koncem = _znacznik(cfg, conn, kontekst, od="2026-01-01", do="2026-06-30")
    bez_konca = _znacznik(cfg, conn, kontekst, od="2026-07-01", stopien="znaczny", podstawa="orzeczenie 3")

    with pytest.raises(NieprawidloweDaneError, match="wcześniejsza"):
        uslugi_place.zamknij_znacznik_niepelnosprawnosci(
            cfg, conn, kontekst=kontekst, znacznik_id=bez_konca, do_tekst="2026-06-30"
        )
    with pytest.raises(NieprawidloweDaneError, match="już koniec"):
        uslugi_place.zamknij_znacznik_niepelnosprawnosci(
            cfg, conn, kontekst=kontekst, znacznik_id=z_koncem, do_tekst="2026-12-31"
        )
    assert conn.execute(
        "SELECT do FROM znacznik_niepelnosprawnosci WHERE id = ?", (bez_konca,)
    ).fetchone()[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'znacznik_niepelnosprawnosci_zamkniety'"
    ).fetchone()[0] == 0


def test_usuniecie_bledu_zostawia_slad_w_dzienniku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    bledny = _znacznik(cfg, conn, kontekst, od="2026-01-01", stopien="umiarkowany")
    assert place_kartoteka.etaty_niepelnosprawnych_w_okresie(conn, date(2026, 6, 1), date(2026, 6, 30)) == Decimal(1)

    uslugi_place.usun_znacznik_niepelnosprawnosci(
        cfg, conn, kontekst=kontekst, znacznik_id=bledny, powod="wpisano orzeczenie innej osoby"
    )

    assert conn.execute("SELECT COUNT(*) FROM znacznik_niepelnosprawnosci").fetchone()[0] == 0
    assert place_kartoteka.etaty_niepelnosprawnych_w_okresie(conn, date(2026, 6, 1), date(2026, 6, 30)) == Decimal(0)
    wpisy = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'znacznik_niepelnosprawnosci_usuniety'"
    ).fetchall()
    assert len(wpisy) == 1 and '"stopien": "umiarkowany"' in wpisy[0][0]
    assert "wpisano orzeczenie innej osoby" in wpisy[0][1]
    with pytest.raises(NieprawidloweDaneError, match="Nie ma takiego znacznika"):
        uslugi_place.usun_znacznik_niepelnosprawnosci(
            cfg, conn, kontekst=kontekst, znacznik_id=bledny, powod="drugi raz"
        )


def test_zfss_przy_znaczniku_fep_odmawia_kwoty(tmp_path, conn, kontekst):
    """50 etatów w 2026 r., jedna osoba ze znacznikiem FEP. Dla niej odpis to 50 % podstawy (art. 5 ust. 3 ustawy
    o ZFŚS), a 37,5 % dla wszystkich dałoby 7848,60 x 0,375 x 50 = 147161,25 zł. Program nie rozdziela etatów
    na zwykłe i FEP, więc odmawia zamiast podać kwotę z jedną stopą."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)
    conn.execute(
        "INSERT INTO ubezpieczony_fep (ubezpieczony_id, od_dnia, podstawa) "
        "VALUES ((SELECT MIN(id) FROM ubezpieczony), '2026-01-01', 'orzeczenie testowe')"
    )
    with pytest.raises(NieprawidloweDaneError, match="FEP") as blad:
        uslugi_place.zestawienie_zfss(conn, 2026, dzisiaj=date(2026, 3, 10))
    assert blad.value.kod == "place.zfss_fep"


def test_zfss_byly_pracownik_z_fep_bez_konca_nie_blokuje_odpisu(tmp_path, conn, kontekst):
    """50 etatów w 2026 r. i były pracownik (nr 51) z umową tylko do 30.06.2025 oraz znacznikiem FEP od 2020 r. bez końca.
    Znacznik przecina rok, ale umowy o pracę w 2026 r. ta osoba nie ma, więc do FEP się nie liczy. Odpis: 7848,60 x 37,5 % x 50 = 147161,25 zł."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 50)
    _pracownik(cfg, conn, kontekst, 51, od="2024-01-01", do="2025-06-30")
    conn.execute(
        "INSERT INTO ubezpieczony_fep (ubezpieczony_id, od_dnia, podstawa) "
        "VALUES ((SELECT MAX(id) FROM ubezpieczony), '2020-01-01', 'orzeczenie testowe')"
    )

    wynik = uslugi_place.zestawienie_zfss(conn, 2026, dzisiaj=date(2026, 3, 10))

    assert wynik.etaty_na_1_stycznia == Decimal("50")
    assert wynik.odpis.kwota == Decimal("147161.25")


def test_zfss_firma_bez_funduszu_z_fep_dostaje_brak_odpisu(tmp_path, conn, kontekst):
    """10 etatów, bez obowiązku ZFŚS i bez wyboru Funduszu na wniosek. Pracownik nr 1 ma znacznik FEP od 1.01.2026
    i jest zatrudniony w 2026 r., ale odpisu nie ma z innego powodu: program pisze „brak odpisu”, a nie odmawia z powodu FEP."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 10)
    conn.execute(
        "INSERT INTO ubezpieczony_fep (ubezpieczony_id, od_dnia, podstawa) "
        "VALUES ((SELECT MIN(id) FROM ubezpieczony), '2026-01-01', 'orzeczenie testowe')"
    )

    wynik = uslugi_place.zestawienie_zfss(conn, 2026, dzisiaj=date(2026, 3, 10))

    assert wynik.odpis.kwota == Decimal("0.00")
    assert "art. 3 ust. 1" in wynik.odpis.powod_braku


def test_zfss_fundusz_na_wniosek_z_obecnym_fep_dalej_odmawia(tmp_path, conn, kontekst):
    """30 etatów w 2026 r., pracodawca wybrał fundusz na wniosek, a pracownik nr 1 ma znacznik FEP od 1.01.2026.
    Odpis powstaje, więc odmowa z powodu FEP zostaje."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 30)
    uslugi_place.ustaw_zfss_dobrowolny(cfg, conn, kontekst=kontekst, wlaczony=True)
    conn.execute(
        "INSERT INTO ubezpieczony_fep (ubezpieczony_id, od_dnia, podstawa) "
        "VALUES ((SELECT MIN(id) FROM ubezpieczony), '2026-01-01', 'orzeczenie testowe')"
    )

    with pytest.raises(NieprawidloweDaneError, match="FEP") as blad:
        uslugi_place.zestawienie_zfss(conn, 2026, dzisiaj=date(2026, 3, 10))
    assert blad.value.kod == "place.zfss_fep"


def test_zestawienie_pfron_osoba_w_stopniu_znacznym_zastrzega_schorzenia(tmp_path, conn, kontekst):
    """30 etatów, jedna osoba z orzeczeniem w stopniu znacznym. Kwota 3030 zł (0,8 etatu) zostaje, ale z zastrzeżeniem:
    program nie zna schorzeń szczególnych, a DEK-I-0 (poz. 32) liczy taką osobę trzy razy, więc wpłata może być za wysoka."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _zatrudnij(cfg, conn, kontekst, 30)
    uslugi_place.zapisz_znacznik_niepelnosprawnosci(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=_pesel_nr(1),
        stopien_tekst="znaczny",
        od_tekst="2026-01-01",
        do_tekst=None,
        podstawa="orzeczenie testowe 1",
    )
    wynik = uslugi_place.zestawienie_pfron(conn, "2026-12", etaty_wylaczone="0", etaty_wylaczone_z_orzeczeniem=None)
    assert wynik.kwota == Decimal("3030")
    assert "schorzeń szczególnych" in wynik.zastrzezenie


def test_zamkniecie_znacznika_ucina_okres_we_wskazniku(tmp_path, conn, kontekst):
    """Orzeczenie bez terminu od 1.01.2026 zamknięte 30.06.2026: w czerwcu osoba liczy się we wskaźniku (1),
    w lipcu już nie (0)."""
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    numer = _znacznik(cfg, conn, kontekst, od="2026-01-01", stopien="umiarkowany")
    uslugi_place.zamknij_znacznik_niepelnosprawnosci(
        cfg, conn, kontekst=kontekst, znacznik_id=numer, do_tekst="2026-06-30"
    )
    assert place_kartoteka.etaty_niepelnosprawnych_w_okresie(conn, date(2026, 6, 1), date(2026, 6, 30)) == Decimal(1)
    assert place_kartoteka.etaty_niepelnosprawnych_w_okresie(conn, date(2026, 7, 1), date(2026, 7, 31)) == Decimal(0)


def test_zamkniecie_nieistniejacego_znacznika_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    with pytest.raises(NieprawidloweDaneError, match="Nie ma takiego znacznika"):
        uslugi_place.zamknij_znacznik_niepelnosprawnosci(
            cfg, conn, kontekst=kontekst, znacznik_id=1, do_tekst="2026-06-30"
        )


def test_usuniecie_bez_powodu_odmawia_bez_usuniecia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, conn, kontekst, 1)
    numer = _znacznik(cfg, conn, kontekst, od="2026-01-01")
    with pytest.raises(NieprawidloweDaneError, match="powód"):
        uslugi_place.usun_znacznik_niepelnosprawnosci(
            cfg, conn, kontekst=kontekst, znacznik_id=numer, powod="   "
        )
    assert conn.execute("SELECT COUNT(*) FROM znacznik_niepelnosprawnosci").fetchone()[0] == 1
