"""Pasek, komunikat i stany: przykłady sprawdzone na wyrenderowanym HTML."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Czynnosc,
    Komunikat,
    Para,
    PasekDzialan,
    Rama,
    RodzajCzynnosci,
    Ton,
)


@dataclass(frozen=True, slots=True)
class _Ekran:
    komunikat: Komunikat | None


def _makro(nazwa: str, argumenty: str, rama: Rama | None = None, **kontekst: object) -> str:
    szablon = (
        '{% from "skladniki.html" import '
        + nazwa
        + " with context %}{{ "
        + nazwa
        + "("
        + argumenty
        + ") }}"
    )
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.from_string(szablon).render(rama=rama or Rama(), **kontekst)


def _baza(rama: Rama | None = None, komunikat: Komunikat | None = None) -> str:
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.get_template("baza.html").render(
        rama=rama or Rama(), e=_Ekran(komunikat=komunikat)
    )


def _konfiguracja_htmx(html: str) -> list[dict[str, object]]:
    dopasowanie = re.search(r"<meta name=\"htmx-config\" content='([^']*)'>", html)
    assert dopasowanie is not None
    konfiguracja: dict[str, list[dict[str, object]]] = json.loads(dopasowanie.group(1))
    return konfiguracja["responseHandling"]


def _wpis(html: str, kod: str) -> dict[str, object]:
    wpisy = [wpis for wpis in _konfiguracja_htmx(html) if wpis["code"] == kod]
    assert len(wpisy) == 1
    return wpisy[0]


def test_pary_pokazuje_wartosc_z_dwiema_liniami_w_dwoch_liniach() -> None:
    html = _makro(
        "pary", "p", p=(Para(etykieta="Adres", wartosc="Jan Kowalski\nul. Długa 1"),)
    )
    assert "Jan Kowalski<br>ul. Długa 1" in html


def test_pary_kopiuje_tekst_z_pola_kopiuj() -> None:
    html = _makro(
        "pary",
        "p",
        p=(Para(etykieta="Do zapłaty", wartosc="1 926,76 zł", kopiuj="1926,76"),),
    )
    assert "1 926,76 zł" in html
    assert 'data-kopiuj="1926,76"' in html


def test_409_pokazuje_komunikat_i_co_dalej() -> None:
    komunikat = Komunikat(
        ton=Ton.BLAD,
        co_sie_stalo="Od przygotowania wersji 2 zmieniły się dane. Nic nie zapisano.",
        co_dalej="Obejrzyj wersję 3 i przyjmij ją.",
    )
    html = _makro("komunikat", "k", k=komunikat)
    assert "Od przygotowania wersji 2 zmieniły się dane. Nic nie zapisano." in html
    assert "Obejrzyj wersję 3 i przyjmij ją." in html
    assert 'role="alert"' in html


def test_422_podmienia_ekran() -> None:
    wpis = _wpis(_baza(), "422")
    assert wpis == {
        "code": "422",
        "swap": True,
        "error": True,
        "target": "#ekran",
        "select": "#ekran",
        "swapOverride": "outerHTML",
    }


def test_500_pokazuje_blad_programu_w_komunikacie() -> None:
    komunikat = Komunikat(
        ton=Ton.BLAD,
        co_sie_stalo="Błąd programu. Wpisane dane zostały w formularzu.",
        co_dalej="Odśwież stan, zanim zapiszesz ponownie.",
    )
    html = _baza(komunikat=komunikat)
    assert "Błąd programu. Wpisane dane zostały w formularzu." in html
    assert "Odśwież stan, zanim zapiszesz ponownie." in html
    wpis = _wpis(html, "[45]..")
    assert wpis["target"] == "#komunikat"
    assert wpis["select"] == "#komunikat"


def test_brak_polaczenia_i_posrednik_maja_tekst_w_szablonie() -> None:
    html = _baza()
    szablon = html[html.index('<template id="brak-polaczenia">') :]
    szablon = szablon[: szablon.index("</template>")]
    assert "Brak połączenia z programem. Wpisane dane zostały w formularzu." in szablon
    assert "Połącz się i zapisz ponownie." in szablon
    assert 'id="komunikat"' in szablon


def test_tylko_odczyt_usuwa_zapis_i_pokazuje_powod() -> None:
    zapis = Czynnosc(
        etykieta="Zapisz",
        adres="/zapis",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="7",
        formularz="formularz-zapisu",
    )
    tylko_odczyt = Rama(tylko_odczyt="Firma jest tylko do odczytu.")
    assert "Zapisz" in _makro("czynnosci", "c", c=(zapis,))

    assert "Zapisz" not in _makro("czynnosci", "c", tylko_odczyt, c=(zapis,))
    assert "Zapisz" not in _makro("naglowek", "t, z, c", tylko_odczyt, t="Tytuł", z="", c=zapis)
    pasek = PasekDzialan(
        glowna=zapis,
        zdanie="Nic nie zapiszesz.",
        powod_blokady="Firma jest tylko do odczytu.",
    )
    html = _makro("pasek", "p", tylko_odczyt, p=pasek)
    assert "Zapisz" not in html
    assert "Firma jest tylko do odczytu." in html


def test_czynnosc_z_powodem_jest_nieaktywna_i_niczego_nie_wysyla() -> None:
    czynnosc = Czynnosc(
        etykieta="Wyślij",
        adres="/wyslij",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="7",
        powod="Brak zgody na ryzyko.",
    )
    html = _makro("czynnosci", "c", c=(czynnosc,))
    assert "disabled" in html
    assert "Brak zgody na ryzyko." in html
    assert "<form" not in html
    assert "hx-post" not in html


def test_naglowek_czynnosc_jest_zwykla_a_glowna_tylko_na_zadanie() -> None:
    czynnosc = Czynnosc(etykieta="Dodaj", adres="/dodaj")
    zwykla = _makro("naglowek", '"Sprzedaż", "", c', c=czynnosc)
    assert "przycisk-glowny" not in zwykla
    glowna = _makro("naglowek", '"Sprzedaż", "", c, glowna=true', c=czynnosc)
    assert glowna.count("przycisk-glowny") == 1


def test_pasek_glowna_czynnosc_jest_glowna_na_tym_samym_elemencie() -> None:
    glowna = Czynnosc(etykieta="Zapisz", adres="/zapisz")
    html = _makro("pasek", "p", p=PasekDzialan(glowna=glowna, zdanie=""))
    assert html.count("przycisk-glowny") == 1
    assert '<a class="przycisk przycisk-glowny" href="/zapisz">Zapisz</a>' in html


def test_zablokowana_glowna_czynnosc_nie_jest_glowna_i_ma_powod() -> None:
    glowna = Czynnosc(etykieta="Zapisz", adres="/zapisz", powod="Brakuje numeru faktury.")
    html = _makro("pasek", "p", p=PasekDzialan(glowna=glowna, zdanie=""))
    assert "przycisk-glowny" not in html
    assert "Brakuje numeru faktury." in html


def test_uwaga_i_blad_maja_slowo_a_zwykly_komunikat_nie() -> None:
    uwaga = _makro("komunikat", "k", k=Komunikat(ton=Ton.UWAGA, co_sie_stalo="Brakuje daty sprzedaży.", co_dalej=""))
    assert '<p class="slowo-tonu">Uwaga</p>' in uwaga
    blad = _makro(
        "komunikat",
        "k",
        k=Komunikat(ton=Ton.BLAD, co_sie_stalo="Błąd programu.", co_dalej="Zamknij stronę i otwórz ją ponownie."),
    )
    assert '<p class="slowo-tonu">Błąd</p>' in blad
    zwykly = _makro("komunikat", "k", k=Komunikat(ton=Ton.ZWYKLY, co_sie_stalo="Zapisano.", co_dalej=""))
    assert "slowo-tonu" not in zwykly


def test_pobranie_nie_uzywa_htmx() -> None:
    czynnosc = Czynnosc(etykieta="Pobierz", adres="/plik", rodzaj=RodzajCzynnosci.POBRANIE)
    html = _makro("czynnosci", "c", c=(czynnosc,))
    assert 'method="post" action="/plik"' in html
    assert "hx-" not in html


def test_druk_nie_wysyla_formularza() -> None:
    czynnosc = Czynnosc(etykieta="Drukuj", adres="", rodzaj=RodzajCzynnosci.DRUK)
    html = _makro("czynnosci", "c", c=(czynnosc,))
    assert "data-drukuj" in html
    assert "<form" not in html
    assert "hx-" not in html


def test_otwarcie_strony_nie_woła_sesji_aktywnej() -> None:
    html = _baza()
    assert 'hx-post="/sesja/aktywna"' in html
    assert 'hx-trigger="input from:body throttle:5m"' in html
    assert 'hx-trigger="load' not in html


def test_laduje_z_adresem_odpytuje_co_dwie_sekundy() -> None:
    html = _makro(
        "laduje",
        "t, a",
        t="Wysyłam fakturę FV/2026/17. Możesz zamknąć tę stronę.",
        a="/odswiez",
    )
    assert 'hx-get="/odswiez"' in html
    assert 'hx-trigger="every 2s"' in html


def test_laduje_bez_adresu_jest_ukryte_do_odpowiedzi_js() -> None:
    html = _makro("laduje", "t", t="Liczę listopad")
    assert "data-laduje" in html
    assert "hidden" in html
