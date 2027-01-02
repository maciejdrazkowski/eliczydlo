"""Potwierdzenie i wynik wysyłki: przykłady sprawdzone na wyrenderowanym HTML."""

from __future__ import annotations

from dataclasses import dataclass, replace

from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    CzescDanych,
    Czynnosc,
    Komunikat,
    Odbiorca,
    Para,
    Potwierdzenie,
    Rama,
    RodzajCzynnosci,
    StanWysylki,
    WynikWysylki,
)


@dataclass(frozen=True, slots=True)
class _Ekran:
    tytul: str = ""
    wynik: WynikWysylki | None = None
    potwierdzenie: Potwierdzenie | None = None
    komunikat: Komunikat | None = None


def _strona(szablon: str, e: _Ekran, rama: Rama | None = None) -> str:
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.get_template(szablon).render(rama=rama or Rama(), e=e)


def _potwierdzenie() -> Potwierdzenie:
    return Potwierdzenie(
        pytanie="Wysłać fakturę FV/2026/17 do KSeF?",
        czesci=(
            CzescDanych(
                tytul="Faktura",
                dane=(Para(etykieta="Numer", wartosc="FV/2026/17"),),
            ),
        ),
        skutki=("Faktura dostanie numer w KSeF i nie da się jej cofnąć.",),
        wykonaj=Czynnosc(
            etykieta="Wyślij fakturę",
            adres="/faktury/17/wyslij",
            rodzaj=RodzajCzynnosci.ZAPIS,
            id_polecenia="pol-17",
            pola=(("dane", "{}"), ("skrot_podgladu", "a1b2")),
            formularz="potwierdzenie-faktura-wyslij",
        ),
        wroc=Czynnosc(etykieta="Wróć", adres="/faktury/17", rodzaj=RodzajCzynnosci.ODCZYT),
    )


_PODSTAWA = Podstawa(eli="DU/2099/1", jednostka="art. 1 ust. 2", cytat="Faktura ma numer NIP nabywcy.")
_ODMOWA = OpisOdmowy(
    kod="faktura.nip_nabywcy",
    komunikat="Faktura nie ma NIP nabywcy.",
    co_dalej="Uzupełnij NIP nabywcy.",
    pole="nabywca.nip",
    przepisy=(_PODSTAWA,),
)


def test_pytanie_jest_naglowkiem_h1_z_fokusem() -> None:
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=_potwierdzenie()))
    assert '<h1 tabindex="-1">Wysłać fakturę FV/2026/17 do KSeF?</h1>' in html


def test_wykonanie_jest_jedynym_glownym_przyciskiem_i_siedzi_w_oknie() -> None:
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=_potwierdzenie()))
    assert html.count("przycisk-glowny") == 1
    assert '<section class="okno-strona">' in html


def test_potwierdzenie_nie_ma_skrotu_wiec_ctrl_enter_nic_nie_wysyla() -> None:
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=_potwierdzenie()))
    assert "aria-keyshortcuts" not in html
    assert "accesskey" not in html


def test_zablokowane_wykonanie_nie_jest_glowne() -> None:
    zablokowane = replace(_potwierdzenie().wykonaj, powod="Brak połączenia z KSeF.")
    potwierdzenie = replace(_potwierdzenie(), wykonaj=zablokowane)
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=potwierdzenie))
    assert "przycisk-glowny" not in html
    assert "Brak połączenia z KSeF." in html


def test_skutki_wroc_i_wykonanie_stoja_w_tej_kolejnosci() -> None:
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=_potwierdzenie()))
    skutki = html.index("Co się stanie")
    wroc = html.index("Wróć")
    wykonanie = html.index("przycisk-nieodwracalny")
    assert skutki < wroc < wykonanie


def test_wykonanie_niesie_id_polecenia_i_pola_potwierdzenia() -> None:
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=_potwierdzenie()))
    assert '<input type="hidden" name="id_polecenia" value="pol-17">' in html
    assert '<input type="hidden" name="dane" value="{}">' in html
    assert '<input type="hidden" name="skrot_podgladu" value="a1b2">' in html


def test_suma_kontrolna_zostaje_polem_a_nie_klawiszem() -> None:
    # Suma podglądu idzie w polu wykonania, więc nie może stać na przycisku jako skrót klawiszowy
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=_potwierdzenie()))
    assert html.count("a1b2") == 1
    assert "aria-keyshortcuts" not in html


def test_przepisz_dodaje_pole_tekstowe_do_wykonania() -> None:
    potwierdzenie = replace(_potwierdzenie(), przepisz="FV/2026/17")
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=potwierdzenie))
    assert "Przepisz „FV/2026/17”, żeby potwierdzić" in html
    assert 'name="przepisz"' in html


def test_bez_przepisz_nie_ma_pola_tekstowego() -> None:
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=_potwierdzenie()))
    assert 'name="przepisz"' not in html


def test_tylko_odczyt_nie_rysuje_wykonania() -> None:
    html = _strona(
        "potwierdzenie.html",
        _Ekran(potwierdzenie=_potwierdzenie()),
        Rama(tylko_odczyt="Firma jest tylko do odczytu."),
    )
    assert 'name="id_polecenia"' not in html
    assert "Wyślij fakturę" not in html


def test_zablokowane_wykonanie_pokazuje_powod_i_nic_nie_wysyla() -> None:
    zablokowane = replace(_potwierdzenie().wykonaj, powod="Brak połączenia z KSeF.")
    potwierdzenie = replace(_potwierdzenie(), wykonaj=zablokowane)
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=potwierdzenie))
    assert "Brak połączenia z KSeF." in html
    assert "disabled" in html
    assert 'name="id_polecenia"' not in html


def test_zmien_wysyla_dane_w_polach_na_adres_zmiany() -> None:
    zmien = Czynnosc(
        etykieta="Zmień",
        adres="/faktury/17/formularz",
        rodzaj=RodzajCzynnosci.ODCZYT,
        pola=(("dane", "{}"),),
    )
    czesc = CzescDanych(tytul="Faktura", zmien=zmien)
    potwierdzenie = replace(_potwierdzenie(), czesci=(czesc,))
    html = _strona("potwierdzenie.html", _Ekran(potwierdzenie=potwierdzenie))
    assert 'hx-post="/faktury/17/formularz"' in html
    assert '<input type="hidden" name="dane" value="{}">' in html


def test_nieznany_wynik_nie_ma_ponownej_wysylki() -> None:
    wynik = WynikWysylki(
        stan=StanWysylki.NIEZNANE,
        odbiorca=Odbiorca.KSEF,
        co="fakturę FV/2026/17",
        sprawdz=Czynnosc(etykieta="Sprawdź stan", adres="/wykonania/17"),
    )
    html = _strona("wynik_wysylki.html", _Ekran(tytul="Wynik wysyłki", wynik=wynik))
    assert "KSeF nie odpowiedział i nie wiadomo, czy przyjął fakturę FV/2026/17. Nie wysyłaj drugi raz." in html
    assert "Sprawdź stan" in html
    assert 'name="id_polecenia"' not in html


def test_nieznany_ma_slowo_uwaga_a_odrzucony_slowo_blad() -> None:
    # Wynik nieznany ma sprawdzenie stanu, bo bez niego nie wiadomo, czy faktura doszła do KSeF
    nieznane = WynikWysylki(
        stan=StanWysylki.NIEZNANE,
        odbiorca=Odbiorca.KSEF,
        co="fakturę FV/2026/17",
        sprawdz=Czynnosc(etykieta="Sprawdź stan", adres="/wykonania/17"),
    )
    html = _strona("wynik_wysylki.html", _Ekran(tytul="Wynik wysyłki", wynik=nieznane))
    assert '<p class="slowo-tonu">Uwaga</p>' in html
    odrzucone = WynikWysylki(stan=StanWysylki.ODRZUCONE, odbiorca=Odbiorca.KSEF, co="fakturę FV/2026/17")
    html = _strona("wynik_wysylki.html", _Ekran(tytul="Wynik wysyłki", wynik=odrzucone))
    assert '<p class="slowo-tonu">Błąd</p>' in html


def test_niewyslane_z_powodem_pokazuje_przepis_i_popraw() -> None:
    wynik = WynikWysylki(
        stan=StanWysylki.NIEWYSLANE,
        odbiorca=Odbiorca.KSEF,
        co="fakturę FV/2026/17",
        powod=_ODMOWA,
        popraw=Czynnosc(etykieta="Popraw fakturę", adres="/faktury/17/popraw"),
    )
    html = _strona("wynik_wysylki.html", _Ekran(tytul="Wynik wysyłki", wynik=wynik))
    assert "Nie wysłano fakturę FV/2026/17." in html
    assert "Faktura nie ma NIP nabywcy." in html
    assert "art. 1 ust. 2" in html
    assert "Faktura ma numer NIP nabywcy." in html
    assert "Popraw fakturę" in html


def test_ten_sam_szablon_rysuje_zus_i_ksef() -> None:
    zus = WynikWysylki(stan=StanWysylki.PRZYJETE, odbiorca=Odbiorca.ZUS, co="plik DRA")
    ksef = WynikWysylki(
        stan=StanWysylki.ODRZUCONE,
        odbiorca=Odbiorca.KSEF,
        co="fakturę FV/2026/17",
        powod=_ODMOWA,
    )
    html_zus = _strona("wynik_wysylki.html", _Ekran(tytul="Wynik wysyłki", wynik=zus))
    html_ksef = _strona("wynik_wysylki.html", _Ekran(tytul="Wynik wysyłki", wynik=ksef))
    assert "ZUS przyjął plik DRA." in html_zus
    assert "KSeF odrzucił fakturę FV/2026/17." in html_ksef


def test_w_toku_odpytuje_adres_odswiez_co_dwie_sekundy() -> None:
    wynik = WynikWysylki(
        stan=StanWysylki.W_TOKU,
        odbiorca=Odbiorca.ZUS,
        co="plik DRA",
        odswiez="/wykonania/17",
    )
    html = _strona("wynik_wysylki.html", _Ekran(tytul="Wynik wysyłki", wynik=wynik))
    assert "Wysyłam plik DRA. Możesz zamknąć tę stronę." in html
    assert 'hx-get="/wykonania/17"' in html
    assert 'hx-trigger="every 2s"' in html
