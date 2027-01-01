"""Pola, formularz i braki: przykłady sprawdzone na wyrenderowanym HTML."""

from __future__ import annotations

import re
from dataclasses import dataclass

import pytest

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Brak,
    Czynnosc,
    Formularz,
    Pole,
    Rama,
    RodzajCzynnosci,
    RodzajPola,
    Sekcja,
    Szkic,
    WymaganaZgoda,
)

PRZELICZ = "/op/faktury/wystaw/przelicz"


@dataclass(frozen=True, slots=True)
class _Ekran:
    komunikat: None = None


def _makro(nazwa: str, argumenty: str, **kontekst: object) -> str:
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
    return env.from_string(szablon).render(rama=Rama(), **kontekst)


def _baza(adres_okresow: str = "") -> str:
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.get_template("baza.html").render(
        rama=Rama(adres_okresow=adres_okresow), e=_Ekran()
    )


def _id(klucz: str) -> str:
    return "p-" + klucz.replace(".", "-")


def _zapis(powod: str = "") -> Czynnosc:
    return Czynnosc(
        etykieta="Zapisz fakturę",
        adres="/faktury/zapis",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="pol-1",
        formularz="faktura",
        powod=powod,
    )


def _formularz(
    *pola: Pole,
    zgody: tuple[WymaganaZgoda, ...] = (),
    szkic: Szkic | None = None,
    zapis: Czynnosc | None = None,
    przelicz: str = "",
) -> str:
    czesci = (Sekcja(tytul="Nabywca", pola=pola),) if pola else ()
    f = Formularz(
        id="faktura",
        zapis=zapis or _zapis(),
        czesci=czesci,
        zgody=zgody,
        szkic=szkic,
        przelicz=przelicz,
    )
    return _makro("formularz", "f", f=f)


def _znacznik(html: str, nazwa: str) -> str:
    dopasowanie = re.search(rf"<{nazwa}[^>]*>", html)
    assert dopasowanie is not None
    return dopasowanie.group(0)


RODZAJE = [
    pytest.param(Pole("nazwa", "Nazwa kontrahenta", RodzajPola.TEKST), id="TEKST"),
    pytest.param(Pole("uwagi", "Uwagi do faktury", RodzajPola.DLUGI_TEKST), id="DLUGI_TEKST"),
    pytest.param(
        Pole("sprzedaz.data", "Data sprzedaży", RodzajPola.DATA, wartosc="15.01.2027"),
        id="DATA",
    ),
    pytest.param(
        Pole("okres", "Miesiąc rozliczenia", RodzajPola.MIESIAC, wartosc="2026-11"),
        id="MIESIAC",
    ),
    pytest.param(Pole("cena", "Cena netto", RodzajPola.KWOTA, wartosc="1000,00"), id="KWOTA"),
    pytest.param(Pole("ilosc", "Ilość", RodzajPola.LICZBA, wartosc="2"), id="LICZBA"),
    pytest.param(
        Pole(
            "forma",
            "Forma płatności",
            RodzajPola.WYBOR,
            wybory=(("gotowka", "Gotówka"), ("przelew", "Przelew")),
        ),
        id="WYBOR",
    ),
    pytest.param(
        Pole(
            "urzad",
            "Urząd skarbowy",
            RodzajPola.LISTA,
            wybory=(("1011", "Warszawa"), ("1012", "Kraków")),
        ),
        id="LISTA",
    ),
    pytest.param(Pole("vat", "Czy płatnik VAT", RodzajPola.TAK_NIE), id="TAK_NIE"),
    pytest.param(Pole("plik", "Plik z danymi", RodzajPola.PLIK), id="PLIK"),
    pytest.param(
        Pole(
            "kontrahent",
            "Kontrahent",
            RodzajPola.PODPOWIEDZ,
            klucz_wyboru="podpowiedz.kontrahent",
            wybory=(("k1", "Jan Kowalski"),),
        ),
        id="PODPOWIEDZ",
    ),
]


@pytest.mark.parametrize("pole", RODZAJE)
def test_kazde_pole_ma_etykiete_i_kontrolke(pole: Pole) -> None:
    html = _makro("pole", "p", p=pole)
    assert re.search(
        rf"<(label|legend)[^>]*>{re.escape(pole.etykieta)}</\1>", html
    ), pole.rodzaj
    assert f'id="{_id(pole.klucz)}"' in html


def test_nieobowiazkowe_pole_ma_dopisek_w_etykiecie() -> None:
    html = _makro(
        "pole", "p", p=Pole("nip", "NIP", RodzajPola.TEKST, opcjonalne=True)
    )
    assert '<label for="p-nip">NIP <span class="opcjonalne">(nieobowiązkowe)</span></label>' in html


def test_blad_stoi_pod_polem_i_jest_opisany_przy_polu() -> None:
    blad = "NIP ma 9 cyfr, a powinien mieć 10. Sprawdź numer na fakturze."
    html = _makro(
        "pole", "p", p=Pole("nip", "NIP", RodzajPola.TEKST, wartosc="123456789", blad=blad)
    )
    assert blad in html
    assert html.index("<input") < html.index(blad)
    assert 'aria-invalid="true"' in html
    assert 'aria-describedby="p-nip-blad"' in html
    assert 'id="p-nip-blad"' in html


def test_po_odmowie_wartosc_pola_zostaje() -> None:
    html = _makro(
        "pole",
        "p",
        p=Pole(
            "sprzedaz.data",
            "Data sprzedaży",
            RodzajPola.DATA,
            wartosc="15.01",
            blad="Wpisz datę z rokiem, na przykład 15.01.2027.",
        ),
    )
    assert 'value="15.01"' in html


def test_podpowiedz_stoi_miedzy_etykieta_a_polem() -> None:
    html = _makro(
        "pole",
        "p",
        p=Pole("nazwa", "Nazwa", RodzajPola.TEKST, podpowiedz="Tak jak na fakturze."),
    )
    assert html.index("<label") < html.index("Tak jak na fakturze.") < html.index("<input")
    assert 'aria-describedby="p-nazwa-podpowiedz"' in html


def test_data_ma_przycisk_kalendarza_z_nazwa_pola() -> None:
    html = _makro(
        "pole",
        "p",
        p=Pole("sprzedaz.data", "Data sprzedaży", RodzajPola.DATA, wartosc="15.01.2027"),
    )
    assert "data-kalendarz" in html
    assert 'data-kalendarz-otworz="p-sprzedaz-data"' in html
    assert 'aria-label="Otwórz kalendarz: Data sprzedaży"' in html


def test_wybor_bez_wyboru_na_starcie() -> None:
    pole = Pole(
        "forma",
        "Forma płatności",
        RodzajPola.WYBOR,
        wybory=(("gotowka", "Gotówka"), ("przelew", "Przelew")),
    )
    assert " checked" not in _makro("pole", "p", p=pole)


def test_wybor_zaznacza_wybrana_pozycje() -> None:
    pole = Pole(
        "forma",
        "Forma płatności",
        RodzajPola.WYBOR,
        wybory=(("gotowka", "Gotówka"), ("przelew", "Przelew")),
        wybrane="przelew",
    )
    html = _makro("pole", "p", p=pole)
    assert html.count(" checked") == 1
    assert 'value="przelew" checked' in html


def test_tak_nie_nie_zaznacza_sie_samo() -> None:
    html = _makro("pole", "p", p=Pole("vat", "Czy płatnik VAT", RodzajPola.TAK_NIE))
    assert " checked" not in html


def test_lista_zaczyna_od_wybierz() -> None:
    html = _makro(
        "pole",
        "p",
        p=Pole(
            "urzad",
            "Urząd skarbowy",
            RodzajPola.LISTA,
            wybory=(("1011", "Warszawa"),),
        ),
    )
    assert html.index('<option value="">wybierz</option>') < html.index("Warszawa")


def test_miesiac_ma_wybrany_miesiac_i_rok() -> None:
    html = _makro(
        "pole",
        "p",
        p=Pole("okres", "Miesiąc rozliczenia", RodzajPola.MIESIAC, wartosc="2026-11"),
    )
    assert '<option value="11" selected>listopad</option>' in html
    assert 'name="okres.rok" value="2026"' in html


def test_podpowiedzi_pokazuja_osiem_wynikow_i_zdanie_o_wiecej_literach() -> None:
    wyniki = tuple((f"k{nr}", f"Kontrahent {nr}") for nr in range(10))
    pole = Pole(
        "kontrahent",
        "Kontrahent",
        RodzajPola.PODPOWIEDZ,
        klucz_wyboru="podpowiedz.kontrahent",
        wybory=wyniki,
    )
    html = _makro("pole", "p", p=pole)
    assert html.count('type="radio"') == 8
    assert "Wpisz więcej liter." in html


def test_podpowiedzi_bez_zdania_gdy_wynikow_jest_malo() -> None:
    pole = Pole(
        "kontrahent",
        "Kontrahent",
        RodzajPola.PODPOWIEDZ,
        klucz_wyboru="podpowiedz.kontrahent",
        wybory=(("k1", "Jan Kowalski"), ("k2", "Anna Nowak")),
    )
    html = _makro("pole", "p", p=pole)
    assert "Wpisz więcej liter." not in html


def test_zwykle_pole_z_przelicz_celuje_w_podsumowanie() -> None:
    html = _makro(
        "pole",
        f'p, przelicz="{PRZELICZ}"',
        p=Pole("cena", "Cena netto", RodzajPola.KWOTA, wartosc="1000,00"),
    )
    assert f'hx-post="{PRZELICZ}"' in html
    assert 'hx-trigger="change"' in html
    assert 'hx-target="#podsumowanie"' in html
    assert 'hx-select="#podsumowanie"' in html
    assert 'hx-swap="outerHTML"' in html


def test_pole_odswieza_w_czesciach_celuje_w_najblizszy_kontener() -> None:
    # Pole TEKST stoi wewnątrz .formularz-czesci, więc podmiana wymienia najbliższy kontener
    html = _makro(
        "pole",
        f'p, przelicz="{PRZELICZ}"',
        p=Pole("rodzaj", "Rodzaj", RodzajPola.TEKST, odswieza=True),
    )
    assert 'hx-target="closest .formularz-czesci"' in html
    assert 'hx-select=".formularz-czesci"' in html
    assert 'hx-sync="this:replace"' in html


def test_pole_listy_odswieza_celuje_w_kontener_za_nim() -> None:
    # Lista stoi przed .formularz-czesci (patrz formularz), więc cel to kontener za nią
    html = _makro(
        "pole",
        f'p, przelicz="{PRZELICZ}"',
        p=Pole("rodzaj", "Rodzaj", RodzajPola.LISTA, wybory=(("1", "Jeden"),), odswieza=True),
    )
    assert 'hx-target="next .formularz-czesci"' in html
    assert 'hx-select=".formularz-czesci"' in html


def test_wybor_odswieza_ma_przelicz_takze_w_formularzu_bez_podsumowania() -> None:
    # Formularz czynności renderuje się z `podsumowanie=false`, a radio odświeżające musi mimo to wysyłać zmianę
    pole = Pole(
        "rodzaj_zmiany",
        "Co zmieniono",
        RodzajPola.WYBOR,
        wybory=(("WKLAD", "Wkład"), ("PODWYZSZENIE_KAPITALU", "Podwyższenie")),
        odswieza=True,
    )
    f = Formularz(
        id="faktura",
        zapis=_zapis(),
        czesci=(Sekcja(tytul="Czynność", pola=(pole,)),),
        przelicz=PRZELICZ,
    )
    html = _makro("formularz", "f, podsumowanie=false", f=f)
    assert f'hx-post="{PRZELICZ}"' in html
    assert 'hx-select=".formularz-czesci"' in html


def test_pole_bez_przelicz_nie_ma_atrybutow_htmx() -> None:
    html = _makro("pole", "p", p=Pole("cena", "Cena netto", RodzajPola.KWOTA))
    assert "hx-" not in html


def test_formularz_ma_ukryty_zapis_jako_pierwszy_przycisk() -> None:
    html = _formularz(Pole("nazwa", "Nazwa", RodzajPola.TEKST))
    assert _znacznik(html, "button") == '<button type="submit" hidden>'
    assert 'name="id_polecenia" value="pol-1"' in html
    assert 'name="csrf" value="token-testowy"' in html


def test_zablokowany_zapis_nie_wysyla_przy_enterze() -> None:
    html = _formularz(
        Pole("nazwa", "Nazwa", RodzajPola.TEKST),
        zapis=_zapis(powod="Firma jest tylko do odczytu."),
    )
    assert _znacznik(html, "button") == '<button type="button" hidden>'
    assert "hx-post" not in _znacznik(html, "form")
    assert 'name="id_polecenia"' not in html


def test_formularz_przekazuje_przelicz_do_pol() -> None:
    html = _formularz(
        Pole("cena", "Cena netto", RodzajPola.KWOTA, wartosc="1000,00"),
        przelicz=PRZELICZ,
    )
    assert f'hx-post="{PRZELICZ}"' in html


def test_zgoda_bez_zaznaczenia_wraca_z_bledem_przy_zgodzie() -> None:
    zgoda = WymaganaZgoda(
        klucz="zgoda_art9a",
        ostrzezenie="Zgoda na wysyłkę przed terminem",
        tresc="Faktura pójdzie do urzędu od razu.",
        zaznaczona=False,
        blad="Zaznacz zgodę, żeby wysłać fakturę.",
    )
    html = _formularz(zgody=(zgoda,))
    pole_zgody = _znacznik(html, r'input type="checkbox"')
    assert " checked" not in pole_zgody
    assert "Zaznacz zgodę, żeby wysłać fakturę." in html
    assert 'aria-describedby="p-zgoda_art9a-blad"' in html
    assert 'id="p-zgoda_art9a-blad"' in html


def test_zaznaczona_zgoda_jest_zaznaczona() -> None:
    zgoda = WymaganaZgoda(
        klucz="zgoda_art9a",
        ostrzezenie="Zgoda na wysyłkę przed terminem",
        tresc="Faktura pójdzie do urzędu od razu.",
        zaznaczona=True,
    )
    html = _formularz(zgody=(zgoda,))
    assert " checked" in _znacznik(html, r'input type="checkbox"')


def test_braki_odsylaja_do_pola_o_tym_samym_id() -> None:
    html_pola = _formularz(
        Pole("sprzedaz.data", "Data sprzedaży", RodzajPola.DATA),
    )
    html_braki = _makro(
        "braki",
        "b",
        b=(Brak(etykieta="Data sprzedaży", klucz="sprzedaz.data"),),
    )
    assert 'href="#p-sprzedaz-data"' in html_braki
    assert 'id="p-sprzedaz-data"' in html_pola


def test_blad_pola_ma_slowo_blad_a_nie_sam_kolor() -> None:
    html = _makro(
        "pole", "p", p=Pole("nip", "NIP", RodzajPola.TEKST, wartosc="123", blad="NIP ma 9 cyfr.")
    )
    assert '<span class="slowo-tonu">Błąd:</span> NIP ma 9 cyfr.' in html


def test_braki_maja_slowo_brakuje_a_nie_sam_kolor() -> None:
    html = _makro("braki", "b", b=(Brak(etykieta="Data sprzedaży", klucz="sprzedaz.data"),))
    assert '<p class="braki-tytul">Brakuje</p>' in html


def test_braki_bez_pozycji_nic_nie_rysuja() -> None:
    assert _makro("braki", "b", b=()).strip() == ""


@pytest.mark.parametrize(
    ("argumenty", "klasa"),
    [
        pytest.param("", "przycisk", id="domyslnie"),
        pytest.param(", glowna=true", "przycisk przycisk-glowny", id="glowna"),
    ],
)
def test_formularz_prosty_przycisk_glowny_tylko_na_zadanie(argumenty: str, klasa: str) -> None:
    # Makro woła `caller()`, więc test renderuje blok `call` zamiast `_makro`
    szablon = (
        '{% from "skladniki.html" import formularz_prosty with context %}'
        '{% call formularz_prosty("/ustawienia-okna", "Zapisz"' + argumenty + ") %}{% endcall %}"
    )
    env = zbuduj_srodowisko(lambda: "token-testowy")
    html = env.from_string(szablon).render(rama=Rama())
    assert f'<button type="submit" class="{klasa}">Zapisz</button>' in html


def test_szkic_wysyla_wlasne_id_polecenia() -> None:
    szkic = Szkic(
        adres="/faktury/szkic",
        id_polecenia="szkic-2",
        pola=(("pozycje.0.cena", "10,00"),),
        zdanie="Szkic zapisany",
    )
    html = _formularz(szkic=szkic)
    assert 'hx-post="/faktury/szkic"' in html
    assert '"id_polecenia": "szkic-2"' in html
    assert "Szkic zapisany" in html


def test_pole_z_listy_braku_bez_wartosci_ma_slowo_brakuje_i_klase() -> None:
    html = _makro("pole", 'p, brakujace=("nazwa",)', p=Pole("nazwa", "Nazwa", RodzajPola.TEKST))
    assert '<span class="brakuje">Brakuje</span>' in html
    assert "pole-brak" in html


def test_pole_z_listy_braku_z_wartoscia_nie_ma_slowa_brakuje() -> None:
    html = _makro(
        "pole",
        'p, brakujace=("nazwa",)',
        p=Pole("nazwa", "Nazwa", RodzajPola.TEKST, wartosc="Jan Kowalski", blad="Nazwa jest za krótka."),
    )
    assert "Brakuje" not in html
    assert "pole-brak" not in html
    assert "Nazwa jest za krótka." in html


def test_nieobowiazkowe_pole_z_listy_braku_nie_ma_slowa_brakuje() -> None:
    html = _makro(
        "pole",
        'p, brakujace=("nip",)',
        p=Pole("nip", "NIP", RodzajPola.TEKST, opcjonalne=True),
    )
    assert "Brakuje" not in html


def test_pole_spoza_listy_braku_nie_ma_slowa_brakuje() -> None:
    html = _makro("pole", 'p, brakujace=("inne",)', p=Pole("nazwa", "Nazwa", RodzajPola.TEKST))
    assert "Brakuje" not in html


def test_formularz_przekazuje_braki_do_pol() -> None:
    f = Formularz(
        id="faktura",
        zapis=_zapis(),
        czesci=(
            Sekcja(
                tytul="Nabywca",
                pola=(
                    Pole("nazwa", "Nazwa", RodzajPola.TEKST),
                    Pole("nip", "NIP", RodzajPola.TEKST, wartosc="1122003017"),
                ),
            ),
        ),
    )
    braki = (Brak(etykieta="Nazwa", klucz="nazwa"), Brak(etykieta="NIP", klucz="nip"))
    html = _makro("formularz", "f, braki=braki", f=f, braki=braki)
    # Pusta nazwa ma słowo, a NIP z wartością z listy braków już nie
    assert html.count("Brakuje") == 1
    assert 'class="pole pole-tekst szer-m pole-brak"' in html
    assert html.count("pole-brak") == 1


def test_formularz_bez_skryptu_i_stylu_w_tresci() -> None:
    html = _formularz(Pole("nazwa", "Nazwa", RodzajPola.TEKST))
    assert "<script" not in html
    assert 'style="' not in html


def test_baza_podaje_miesiac_z_adresu_okresow() -> None:
    html = _baza("/okres?miesiac=2026-11")
    assert '<meta name="kalendarz-miesiac" content="2026-11">' in html


def test_baza_bez_miesiaca_zostawia_pusty_wpis() -> None:
    html = _baza("/okres")
    assert '<meta name="kalendarz-miesiac" content="">' in html


def test_baza_laduje_kalendarz_i_arkusz_skladnikow() -> None:
    html = _baza()
    assert '<script src="/statyczne/kalendarz.js" defer></script>' in html
    assert '<link rel="stylesheet" href="/statyczne/skladniki.css">' in html
