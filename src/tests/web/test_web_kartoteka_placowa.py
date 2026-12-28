"""Osoby i umowy płacowe na stronie: skutek w bazie i dzienniku, PESEL nigdy na
stronie ani w wyniku operacji, odmowa usługi bez zapisu, korekta i zakończenie
umowy i stopy, odmowa zmiany okresu rozliczonego w DRA, tor OBA (obie formy).

MUTACJA-DOWOD: w `uslugi/place.py::_sprawdz_dra` wyłączenie wywołania (np. `return`
na początku) -> czerwony `test_korekta_okresu_w_dra_to_odmowa`. Po cofnięciu zielono.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.place import pfron as place_pfron
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi.place import PODPOWIEDZ_ZRODLA_STOPY
from eliczydlo.web.trasy import kartoteka_placowa as trasa

from tests.dane_zgloszenia import DANE_OSOBY
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tabele
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, wiersze

PESEL = "90010100009"
PESEL_STUDENTKA = "05261500209"  # 2005-06-15, student do 26 lat
URL = "/kartoteka-placowa"


def _umowa(klient, csrf, token=TOKEN, **zmiany):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "imie": "Anna",
        "nazwisko": "Testowa",
        "pesel": PESEL,
        "rodzaj": "umowa_o_prace",
        "odplatnosc": "tak",
        "kod_tytulu": "011000",
        "kup": "podstawowe",
        "pit2": "tak",
        "pit2_platnikow": "1",
        "wniosek_31c": "nie",
        "ppk": "nie_uczestniczy",
        "obowiazuje_od": "2026-01-01",
        "obowiazuje_do": "",
        "wymiar_etatu": "1/1" if zmiany.get("rodzaj", "umowa_o_prace") == "umowa_o_prace" else "",
    }
    return klient.post(f"{URL}/umowa", data={**dane, **zmiany})


def _id_umowy(ustawienia) -> int:
    return int(wiersze(ustawienia, "SELECT id FROM umowa_placowa")[0][0])


def _blok_select(html: str, id_pola: str) -> str:
    """Jedno pole <select> po id, żeby asercje nie trafiały w pole z innego formularza na tej stronie."""
    poczatek = html.index(f'<select id="{id_pola}"')
    return html[poczatek : html.index("</select>", poczatek)]


def _kup_w_korekcie(html: str) -> dict[str, bool]:
    """KUP w formularzu korekty umowy: wartość -> czy da się ją wybrać (bez `hidden` i `disabled`)."""
    return {
        wartosc: not re.search(r"\b(hidden|disabled)\b", atrybuty)
        for wartosc, atrybuty in re.findall(r'<option value="(\w+)"([^>]*)>', _blok_select(html, "skoryguj-kup"))
    }


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_ekran_otwarty_na_obu_formach(klient, konto, csrf_sesji, forma_prawna):
    assert klient.get(URL).status_code == 200, forma_prawna


def test_podpowiedz_zrodla_stopy_w_formularzu_jak_w_cli(klient, konto, csrf_sesji):
    """Formularz dodania stopy na stronie pokazuje tę samą podpowiedź źródła,
    którą usługa daje w CLI (PODPOWIEDZ_ZRODLA_STOPY, art. 28 ust. 1 ustawy
    wypadkowej albo informacja ZUS)."""
    assert f'placeholder="{PODPOWIEDZ_ZRODLA_STOPY}"' in klient.get(URL).text


@pokrywa_mutacje("zapisz_umowe_placowa")
@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_dodaj_umowe_zapisuje_wiersz_zakres_i_dziennik(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    odp = _umowa(klient, csrf_sesji)
    assert odp.status_code == 200 and "Zapisano umowę" in odp.text, odp.text
    assert wiersze(
        ustawienia, "SELECT ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, kod_tytulu FROM umowa_placowa"
    ) == [(1, "umowa_o_prace", "2026-01-01", None, "011000")]
    # Umowa o pracę niesie wszystkie pięć składek; zakres wyprowadza usługa z rodzaju.
    assert sorted(w[0] for w in wiersze(ustawienia, "SELECT skladka FROM zakres_skladek_umowy")) == [
        "chorobowe",
        "emerytalne",
        "rentowe",
        "wypadkowe",
        "zdrowotne",
    ]
    assert liczba_dziennika(ustawienia, "umowa_placowa_zapisana") == 1
    # Powtórka tych samych danych tym samym tokenem to wynik pierwszego zapisu, nie nowe wysyłanie
    # (`konta.magazyn.zarezerwuj_token`: powtórka dotyczy tego samego klucza, czyli tego samego skrótu danych).
    # Sam wiersz tu tokenu nie dowodzi, bo nakładanie umów tej osoby odmówiłoby drugiej bez niego; dowodzi go tekst powtórki.
    powtorka = _umowa(klient, csrf_sesji)
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, "SELECT id FROM umowa_placowa")) == 1


@pokrywa_mutacje("zapisz_umowe_placowa")
def test_pesel_nie_wraca_na_strone_ani_do_dziennika(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(klient, csrf_sesji)
    assert PESEL not in odp.text
    assert PESEL not in klient.get(URL).text
    # PESEL nie wchodzi do dziennika zdarzeń (`dane_po` niesie tylko dane umowy).
    assert wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE dane_po LIKE ?", (f"%{PESEL}%",)) == [(0,)]
    # Na stronie tylko zamaskowany numer.
    assert "900101•••••" in klient.get(URL).text


@pokrywa_mutacje("zapisz_umowe_placowa")
def test_kod_brak_przy_umowie_o_prace_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(klient, csrf_sesji, token=TOKEN + "b", kod_tytulu="brak")
    assert "komunikat-blad" in odp.text and "Podaj kod tytułu 011000" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM umowa_placowa") == []


@pokrywa_mutacje("zapisz_umowe_placowa")
def test_zly_pesel_to_odmowa_bez_numeru_w_komunikacie(klient, konto, csrf_sesji, ustawienia, web_db):
    odp = _umowa(klient, csrf_sesji, token=TOKEN + "p", pesel="90010100017")
    assert "komunikat-blad" in odp.text and "90010100017" not in odp.text
    assert wiersze(ustawienia, "SELECT id FROM umowa_placowa") == []
    assert "90010100017" not in str(web_db.execute("SELECT wynik FROM token_operacji").fetchall())


def test_rezygnacja_z_ppk_zapisuje_date_w_umowie(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(klient, csrf_sesji, ppk="nie_uczestniczy", ppk_rezygnacja="2026-06-30")
    assert "Zapisano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT ppk, ppk_rezygnacja FROM umowa_placowa") == [
        ("nie_uczestniczy", "2026-06-30")
    ]


def test_rezygnacja_z_ppk_przy_uczestniczy_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(klient, csrf_sesji, token=TOKEN + "r", ppk="uczestniczy", ppk_rezygnacja="2026-06-30")
    assert "komunikat-blad" in odp.text and "wyłącznie umowy bez uczestnictwa" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM umowa_placowa") == []


@pokrywa_mutacje("zakoncz_umowe_placowa")
def test_zakoncz_umowe_ustawia_date_konca_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "z",
            "umowa_id": str(_id_umowy(ustawienia)),
            "obowiazuje_do": "2026-06-30",
        },
    )
    assert "zakończona z dniem 2026-06-30" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM umowa_placowa") == [("2026-06-30",)]
    assert liczba_dziennika(ustawienia, "umowa_placowa_zakonczona") == 1


@pokrywa_mutacje("zapisz_stope_wypadkowa")
def test_dodaj_stope_zapisuje_wiersz_z_zrodlem_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{URL}/stopa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "s",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "1,67",
            "podstawa": "informacja ZUS 2026",
        },
    )
    assert "Zapisano stopę wypadkową" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_od, obowiazuje_do, stopa, podstawa FROM stopa_wypadkowa_platnika") == [
        ("2026-01-01", None, "1.67", "informacja ZUS 2026")
    ]
    assert liczba_dziennika(ustawienia, "stopa_wypadkowa_zapisana") == 1


@pokrywa_mutacje("zapisz_stope_wypadkowa")
def test_stopa_bez_zrodla_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{URL}/stopa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "x",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "1,67",
            "podstawa": "",
        },
    )
    assert "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM stopa_wypadkowa_platnika") == []


def test_oswiadczenie_nie_wymaga_wyboru_w_formularzu_dodania_i_korekty(klient, konto, csrf_sesji, ustawienia):
    """Oświadczenie o innym tytule dotyczy tylko zlecenia. Select z `required` nie pozwala przeglądarce wysłać
    umowy o pracę ani zwykłego zlecenia bez oświadczenia, a usługa brak oświadczenia przyjmuje. Test sprawdza
    oba formularze (dodania i korekty), bo testy POST omijają walidację przeglądarki."""
    _umowa(klient, csrf_sesji)
    umowa_id = _id_umowy(ustawienia)
    assert " required" not in _blok_select(klient.get(URL).text, "oswiadczenie")
    assert " required" not in _blok_select(klient.get(f"{URL}?skoryguj={umowa_id}").text, "skoryguj-oswiadczenie")


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_formularz_korekty_umowy_pokazuje_obecne_wartosci_i_korekta_ich_nie_kasuje(
    klient, konto, csrf_sesji, ustawienia
):
    """Zlecenie z dobrowolnym chorobowym, końcem 2026-12-31 i PIT-2 u dwóch płatników. Formularz korekty
    po wyborze umowy pokazuje te wartości (jak okno). Korekta wysłana z nimi nie kasuje końca, liczby
    płatników ani chorobowego; pusty formularz kasowałby je cicho."""
    _umowa(
        klient, csrf_sesji, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", wymiar_etatu="",
        obowiazuje_do="2026-12-31", pit2_platnikow="2", dobrowolne_chorobowe="1",
    )
    umowa_id = _id_umowy(ustawienia)

    html = klient.get(f"{URL}?skoryguj={umowa_id}").text

    assert f'<option value="{umowa_id}" selected>' in html
    assert f'<input type="hidden" name="umowa_id" value="{umowa_id}">' in html
    assert 'name="obowiazuje_do" value="2026-12-31"' in html
    assert '<option value="2" selected>' in html
    assert 'name="dobrowolne_chorobowe" value="1" checked' in html
    assert re.search(r'<details class="sekcja" open>\s*<summary>Skoryguj umowę</summary>', html)

    odp = klient.post(
        f"{URL}/skoryguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "skoryguj-wartosci",
            "umowa_id": str(umowa_id),
            "rodzaj": "umowa_zlecenia",
            "odplatnosc": "tak",
            "kod_tytulu": "041100",
            "kup": "procent20",
            "pit2": "tak",
            "pit2_platnikow": "2",
            "wniosek_31c": "nie",
            "ppk": "nie_uczestniczy",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-12-31",
            "dobrowolne_chorobowe": "1",
        },
    )
    assert "Skorygowano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do, pit2_platnikow FROM umowa_placowa") == [("2026-12-31", 2)]
    assert ("chorobowe",) in wiersze(ustawienia, "SELECT skladka FROM zakres_skladek_umowy")


@pytest.mark.parametrize(
    "rodzaj, kod, kup_zapisany, wybieralne",
    [
        # Ręcznie z art. 22 ust. 9 ustawy o PIT: umowa o pracę ma trzy KUP, zlecenie trzy inne.
        ("umowa_o_prace", "011000", "podstawowe", {"podstawowe", "podwyzszone", "tworca"}),
        ("umowa_zlecenia", "041100", "procent20", {"procent20", "brak", "tworca"}),
    ],
)
def test_korekta_pokazuje_wybieralne_kup_dla_zapisanego_rodzaju(
    klient, konto, csrf_sesji, ustawienia, rodzaj, kod, kup_zapisany, wybieralne
):
    """Wypełniony formularz korekty pokazuje jako wybieralne dokładnie KUP dopuszczone dla zapisanego rodzaju
    i odpłatności. Nie trzeba przestawiać rodzaju ani odpłatności, żeby wybrać inny KUP."""
    _umowa(klient, csrf_sesji, rodzaj=rodzaj, kod_tytulu=kod, kup=kup_zapisany)
    umowa_id = _id_umowy(ustawienia)

    html = klient.get(f"{URL}?skoryguj={umowa_id}").text

    assert {wartosc for wartosc, ok in _kup_w_korekcie(html).items() if ok} == wybieralne


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_zlecenia_zapisuje_kup_tworcy_wybrany_z_formularza(klient, konto, csrf_sesji, ustawienia):
    """Zlecenie z KUP 20 %: wybór „tworca” w formularzu korekty idzie do zapisu bez przestawiania rodzaju
    i odpłatności. Zapis dostaje to, co wybrano, a KUP w wierszu zmienia się na „tworca”."""
    _umowa(klient, csrf_sesji, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20")
    umowa_id = _id_umowy(ustawienia)
    assert _kup_w_korekcie(klient.get(f"{URL}?skoryguj={umowa_id}").text)["tworca"]

    odp = klient.post(
        f"{URL}/skoryguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "skoryguj-tworca",
            "umowa_id": str(umowa_id),
            "rodzaj": "umowa_zlecenia",
            "odplatnosc": "tak",
            "kod_tytulu": "041100",
            "kup": "tworca",
            "pit2": "tak",
            "pit2_platnikow": "1",
            "wniosek_31c": "nie",
            "ppk": "nie_uczestniczy",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
        },
    )
    assert "Skorygowano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT kup FROM umowa_placowa") == [("tworca",)]


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_umowy_bez_kodu_pokazuje_brak_i_zapis_z_brakiem_przechodzi(
    klient, konto, csrf_sesji, ustawienia
):
    """Umowa o dzieło nie ma kodu tytułu. Formularz korekty pokazuje „brak”, jak przy dodaniu, więc korekta
    bez ruszania kodu nie kończy się odmową „Uzupełnij: kod tytułu”."""
    _umowa(
        klient, csrf_sesji, rodzaj="umowa_o_dzielo", kup="tworca", kod_tytulu="brak",
        pit2="nie", wymiar_etatu="", dzielo_na_rzecz_pracodawcy="nie",
    )
    umowa_id = _id_umowy(ustawienia)

    html = klient.get(f"{URL}?skoryguj={umowa_id}").text
    assert '<option value="brak" selected>' in _blok_select(html, "skoryguj-kod_tytulu")

    odp = klient.post(
        f"{URL}/skoryguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "skoryguj-brak",
            "umowa_id": str(umowa_id),
            "rodzaj": "umowa_o_dzielo",
            "odplatnosc": "tak",
            "kod_tytulu": "brak",
            "kup": "tworca",
            "pit2": "nie",
            "pit2_platnikow": "1",
            "wniosek_31c": "nie",
            "ppk": "nie_uczestniczy",
            "wymiar_etatu": "",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "dzielo_na_rzecz_pracodawcy": "nie",
        },
    )
    assert "Skorygowano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT kod_tytulu FROM umowa_placowa") == [(None,)]


@pokrywa_mutacje("skoryguj_stope_wypadkowa")
def test_formularz_korekty_stopy_pokazuje_obecne_wartosci(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{URL}/stopa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "stopa-pokaz",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-06-30",
            "stopa": "1,67",
            "podstawa": "art. 28 ust. 1 ustawy wypadkowej",
        },
    )
    stopa_id = int(wiersze(ustawienia, "SELECT id FROM stopa_wypadkowa_platnika")[0][0])

    html = klient.get(f"{URL}?skoryguj_stope={stopa_id}").text

    assert f'<option value="{stopa_id}" selected>' in html
    assert f'<input type="hidden" name="stopa_id" value="{stopa_id}">' in html
    assert 'name="obowiazuje_od" value="2026-01-01"' in html
    assert 'name="obowiazuje_do" value="2026-06-30"' in html
    assert 'name="stopa" value="1,67"' in html
    assert 'name="podstawa" value="art. 28 ust. 1 ustawy wypadkowej"' in html
    assert re.search(r'<details class="sekcja" open>\s*<summary>Skoryguj stopę wypadkową</summary>', html)


def test_wybor_nieistniejacej_umowy_do_korekty_to_404(klient, konto, csrf_sesji, ustawienia):
    assert klient.get(f"{URL}?skoryguj=999999").status_code == 404


def _zasiej_zlozenie_dra(ustawienia) -> None:
    """Wpis złożenia DRA za 2026-01 w rejestrze (tabela `zlozenie`), zatwierdzony."""
    from eliczydlo.klienci import sesja as sesja_bazy

    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('zus_dra', 'ZUS DRA', '2026-01', '2026-02-10T10:00:00Z', 'wyslane', 'program')"
        )
        conn.commit()
    finally:
        conn.close()


def _zapisz_umowe_i_stope(klient, csrf, ustawienia, rodzaj="umowa_o_prace", **zmiany):
    _umowa(klient, csrf, rodzaj=rodzaj, **zmiany)
    return _id_umowy(ustawienia)


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_umowy_zmienia_wiersz_i_zostawia_dziennik(klient, konto, csrf_sesji, ustawienia):
    umowa_id = _zapisz_umowe_i_stope(klient, csrf_sesji, ustawienia)
    odp = klient.post(
        f"{URL}/skoryguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "skoryguj",
            "umowa_id": str(umowa_id),
            "rodzaj": "umowa_o_prace",
            "wymiar_etatu": "1/1",
            "odplatnosc": "tak",
            "kod_tytulu": "011000",
            "kup": "podwyzszone",
            "pit2": "nie",
            "pit2_platnikow": "1",
            "wniosek_31c": "nie",
            "ppk": "nie_uczestniczy",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "2026-06-30",
        },
    )
    assert "Skorygowano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT kup, pit2, obowiazuje_do FROM umowa_placowa") == [
        ("podwyzszone", 0, "2026-06-30")
    ]
    assert liczba_dziennika(ustawienia, "umowa_placowa_skorygowana") == 1
    assert PESEL not in odp.text


@pytest.mark.parametrize(
    "pole, komunikat",
    [("pit2_platnikow", "liczba płatników PIT-2"), ("wniosek_31c", "wniosek o niepobieranie zaliczek")],
)
@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_z_pustym_wyborem_platnikow_albo_wniosku_to_odmowa(
    klient, konto, csrf_sesji, ustawienia, pole, komunikat
):
    """Umowa zlecenia z PIT-2 u dwóch płatników (1/24) i bez wniosku z art. 31c. Pusty wybór „— wybierz —”
    w korekcie cicho zamieniał się w jednego płatnika (1/12, zaniżona zaliczka) albo w „nie”. Teraz odmowa
    z nazwą pola i wiersz zostaje bez zmian."""
    _umowa(klient, csrf_sesji, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", wymiar_etatu="", pit2_platnikow="2")
    umowa_id = _id_umowy(ustawienia)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + f"skoryguj-pusty-{pole}",
        "umowa_id": str(umowa_id),
        "rodzaj": "umowa_zlecenia",
        "odplatnosc": "tak",
        "kod_tytulu": "041100",
        "kup": "procent20",
        "pit2": "tak",
        "pit2_platnikow": "2",
        "wniosek_31c": "nie",
        "ppk": "nie_uczestniczy",
        "obowiazuje_od": "2026-01-01",
        "obowiazuje_do": "",
        pole: "",
    }

    odp = klient.post(f"{URL}/skoryguj", data=dane)

    assert f"Uzupełnij: {komunikat}." in odp.text, odp.text
    assert "Skorygowano umowę" not in odp.text
    assert wiersze(ustawienia, "SELECT pit2_platnikow, wniosek_31c FROM umowa_placowa") == [(2, 0)]
    assert liczba_dziennika(ustawienia, "umowa_placowa_skorygowana") == 0


@pytest.mark.parametrize("pole", ["pit2_platnikow", "wniosek_31c"])
@pokrywa_mutacje("dodaj_umowe")
def test_dodanie_z_pustym_wyborem_platnikow_albo_wniosku_to_odmowa(klient, konto, csrf_sesji, ustawienia, pole):
    """Dodanie umowy z pustym „— wybierz —” przy PIT-2 albo art. 31c nie zapisuje wiersza z domyślną wartością."""
    odp = _umowa(klient, csrf_sesji, **{pole: ""})
    assert "Wybierz:" in odp.text, odp.text
    assert "Zapisano umowę" not in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM umowa_placowa") == [(0,)]


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_bez_liczby_platnikow_i_wniosku_odmawia_i_nie_rusza_umowy(klient, konto, csrf_sesji, ustawienia):
    """Korekta bez pól PIT-2 i art. 31c nie dostaje ich po cichu. Odmowa wymienia brakujące pola, a umowa
    z końcem 2026-12-31, dwoma płatnikami i chorobowym zostaje bez zmian."""
    _umowa(
        klient, csrf_sesji, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", wymiar_etatu="",
        obowiazuje_do="2026-12-31", pit2_platnikow="2", dobrowolne_chorobowe="1",
    )
    umowa_id = _id_umowy(ustawienia)

    odp = klient.post(
        f"{URL}/skoryguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "skoryguj-bez-pol",
            "umowa_id": str(umowa_id),
            "rodzaj": "umowa_zlecenia",
            "odplatnosc": "tak",
            "kod_tytulu": "041100",
            "kup": "procent20",
            "pit2": "tak",
            "ppk": "nie_uczestniczy",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "dobrowolne_chorobowe": "1",
        },
    )
    assert "Skorygowano umowę" not in odp.text
    assert "Uzupełnij: liczba płatników PIT-2, wniosek o niepobieranie zaliczek." in odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do, pit2_platnikow FROM umowa_placowa") == [("2026-12-31", 2)]
    assert liczba_dziennika(ustawienia, "umowa_placowa_skorygowana") == 0


@pokrywa_mutacje("zakoncz_stope_wypadkowa")
def test_zakonczenie_stopy_ustawia_date_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{URL}/stopa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "stopa-1",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "1,67",
            "podstawa": "art. 28 ust. 1 ustawy wypadkowej",
        },
    )
    stopa_id = int(wiersze(ustawienia, "SELECT id FROM stopa_wypadkowa_platnika")[0][0])
    odp = klient.post(
        f"{URL}/stopa/zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "stopa-zakoncz",
            "stopa_id": str(stopa_id),
            "obowiazuje_do": "2026-06-30",
        },
    )
    assert "Stopa nr" in odp.text and "zakończona" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM stopa_wypadkowa_platnika") == [("2026-06-30",)]
    assert liczba_dziennika(ustawienia, "stopa_wypadkowa_zakonczona") == 1


@pokrywa_mutacje("skoryguj_stope_wypadkowa")
def test_korekta_stopy_zmienia_wartosc_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{URL}/stopa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "stopa-2",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "1,67",
            "podstawa": "art. 28 ust. 1 ustawy wypadkowej",
        },
    )
    stopa_id = int(wiersze(ustawienia, "SELECT id FROM stopa_wypadkowa_platnika")[0][0])
    odp = klient.post(
        f"{URL}/stopa/skoryguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "stopa-skoryguj",
            "stopa_id": str(stopa_id),
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "1,80",
            "podstawa": "informacja ZUS 2026",
        },
    )
    assert "Skorygowano stopę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT stopa, podstawa FROM stopa_wypadkowa_platnika") == [
        ("1.80", "informacja ZUS 2026")
    ]
    assert liczba_dziennika(ustawienia, "stopa_wypadkowa_skorygowana") == 1


def test_korekta_okresu_w_dra_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    """Okres 2026-01 złożony w DRA (zlozenie, kanał zus_dra, status wyslane) blokuje
    zmianę stopy obejmującej ten miesiąc: odmowa z nazwanym okresem, wiersz bez zmian."""
    klient.post(
        f"{URL}/stopa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "stopa-dra",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "1,67",
            "podstawa": "art. 28 ust. 1 ustawy wypadkowej",
        },
    )
    stopa_id = int(wiersze(ustawienia, "SELECT id FROM stopa_wypadkowa_platnika")[0][0])
    _zasiej_zlozenie_dra(ustawienia)
    odp = klient.post(
        f"{URL}/stopa/skoryguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "stopa-dra-skoryguj",
            "stopa_id": str(stopa_id),
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "2,00",
            "podstawa": "informacja ZUS 2026",
        },
    )
    assert "komunikat-blad" in odp.text and "2026-01" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT stopa FROM stopa_wypadkowa_platnika") == [("1.67",)]
    assert liczba_dziennika(ustawienia, "stopa_wypadkowa_skorygowana") == 0


def test_student_do_26_z_oswiadczeniem_bez_kodu_i_zakresu_bez_pesel_w_dzienniku(
    klient, konto, csrf_sesji, ustawienia
):
    odp = _umowa(
        klient,
        csrf_sesji,
        pesel=PESEL_STUDENTKA,
        rodzaj="umowa_zlecenia",
        kod_tytulu="brak",
        kup="procent20",
        obowiazuje_od="2026-01-01",
        obowiazuje_do="2026-06-30",
        oswiadczenie="student_do_26",
        oswiadczenie_data="2026-01-01",
    )
    assert "Zapisano umowę" in odp.text, odp.text
    # Student do 26 lat na zleceniu: bez kodu tytułu i bez składek, zdrowotne też.
    assert wiersze(ustawienia, "SELECT kod_tytulu FROM umowa_placowa") == [(None,)]
    assert wiersze(ustawienia, "SELECT skladka FROM zakres_skladek_umowy") == []
    # PESEL studentki (ten, który poszedł do formularza) nie wraca ani na stronę, ani do dziennika.
    assert PESEL_STUDENTKA not in odp.text
    assert PESEL_STUDENTKA not in str(wiersze(ustawienia, "SELECT * FROM dziennik_zdarzen"))


def test_dzielo_z_kup_tworcy_ze_strony_bez_kodu_i_skladek(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(
        klient, csrf_sesji, rodzaj="umowa_o_dzielo", kup="tworca", kod_tytulu="brak",
        pit2="nie", wymiar_etatu="", dzielo_na_rzecz_pracodawcy="nie",
    )
    assert odp.status_code == 200 and "Zapisano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT rodzaj, kup, kod_tytulu FROM umowa_placowa") == [
        ("umowa_o_dzielo", "tworca", None)
    ]
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM zakres_skladek_umowy") == [(0,)]


def test_dzielo_bez_odpowiedzi_o_pracodawce_odmawia_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(
        klient, csrf_sesji, rodzaj="umowa_o_dzielo", kup="tworca", kod_tytulu="brak",
        pit2="nie", wymiar_etatu="",
    )
    assert "Zapisano umowę" not in odp.text
    assert "na rzecz własnego pracodawcy" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM umowa_placowa") == [(0,)]


def test_dzielo_na_rzecz_pracodawcy_ze_strony_zapisuje_odpowiedz(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(
        klient, csrf_sesji, rodzaj="umowa_o_dzielo", kup="tworca", kod_tytulu="brak",
        pit2="nie", wymiar_etatu="", dzielo_na_rzecz_pracodawcy="tak",
    )
    assert "Zapisano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT dzielo_na_rzecz_pracodawcy FROM umowa_placowa") == [(1,)]


def test_pit2_dla_dwoch_platnikow_bez_oswiadczenia_odmawia_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(klient, csrf_sesji, pit2="nie", pit2_platnikow="2")
    assert "Zapisano umowę" not in odp.text
    assert "oświadczenia PIT-2" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM umowa_placowa") == [(0,)]


def _liczba_zgloszonych(monkeypatch, liczba: int) -> None:
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka,
        "liczba_ubezpieczonych_do_stopy",
        lambda conn, dzien, *, dolicz_wlasciciela: Fraction(liczba + dolicz_wlasciciela),
    )


def test_strona_do_dziewieciu_bez_stopy_nie_pisze_braku_i_podaje_zakres(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    """Przy do dziewięciu ubezpieczonych stopa jest z rozporządzenia: strona nie straszy
    „Brak wpisanej stopy”, a formularz stopy podpowiada zakres z rejestru. Piaskownica to JDG,
    więc właściciel dolicza się do ośmiu zgłoszonych: razem dziewięciu."""
    _liczba_zgloszonych(monkeypatch, 8)
    odp = klient.get(URL)
    assert odp.status_code == 200
    assert "Brak wpisanej stopy" not in odp.text
    assert "1,67 %" in odp.text
    assert "od 0,40 do 8,12 %" in odp.text


def test_strona_od_dziesieciu_bez_stopy_pisze_brak(klient, konto, csrf_sesji, ustawienia, monkeypatch):
    _liczba_zgloszonych(monkeypatch, 9)
    odp = klient.get(URL)
    assert odp.status_code == 200
    assert "Brak wpisanej stopy wypadkowej." in odp.text


@pokrywa_mutacje("zapisz_status_osoby")
def test_status_osoby_ze_strony_zapisuje_karte_i_kod_w_dra(klient, konto, csrf_sesji, ustawienia):
    """Emerytura i stopień 2 z formularza idą na kartę osoby; strona pokazuje zapis."""
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/status-osoby",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "status",
            "pesel": PESEL,
            "prawo_emerytury_renty": "emerytura",
            "stopien": "2",
            "od_dnia": "2026-11-01",
        },
    )
    assert "Zapisano status osoby" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony") == [
        ("1", "2")
    ]
    assert liczba_dziennika(ustawienia, "status_osoby_zapisany") == 1


@pokrywa_mutacje("zapisz_dane_zgloszenia_osoby")
def test_dane_osoby_ze_strony_zapisuja_nazwisko_rodowe_i_obywatelstwo(klient, konto, csrf_sesji, ustawienia):
    """Nazwisko rodowe i obywatelstwo z formularza idą na kartę osoby; strona pokazuje zapis."""
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/dane-osoby",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "dane", "pesel": PESEL, **DANE_OSOBY},
    )
    assert "Zapisano dane osoby do zgłoszenia" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT nazwisko_rodowe, obywatelstwo FROM ubezpieczony") == [
        ("Testowa", "polskie")
    ]
    assert wiersze(ustawienia, "SELECT kod_zawodu, zameldowanie_kod FROM ubezpieczony") == [("214301", "00001")]
    assert liczba_dziennika(ustawienia, "dane_zgloszenia_osoby_zapisane") == 1


def test_status_osoby_ze_strony_zla_wartosc_odmawia_bez_zmiany(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/status-osoby",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "status-zle",
            "pesel": PESEL,
            "prawo_emerytury_renty": "emerytura",
            "stopien": "7",
            "od_dnia": "2026-11-01",
        },
    )
    assert "Stopień niepełnosprawności" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT stopien_niepelnosprawnosci FROM ubezpieczony") == [("0",)]


@pokrywa_mutacje("potwierdz_ciaglosc_zgloszenia_iwa")
def test_ciaglosc_iwa_ze_strony_zapisuje_rok(klient, konto, csrf_sesji, ustawienia):
    """Potwierdzenie ciągłości ZUS-IWA z formularza zapisuje rok, a strona to pokazuje."""
    odp = klient.post(
        f"{URL}/iwa-ciaglosc",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "iwa", "rok": "2027"},
    )
    assert "Potwierdzono ciągłość zgłoszenia w ZUS za 2027" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT rok FROM iwa_ciaglosc_zgloszenia") == [(2027,)]


@pokrywa_mutacje("zakoncz_znacznik_fep")
def test_zakoncz_fep_ze_strony_zapisuje_koniec_i_odmawia_bez_daty(klient, konto, csrf_sesji, ustawienia):
    """Zakończenie znacznika FEP z formularza zapisuje ostatni dzień obowiązku; bez daty to odmowa bez zmiany wiersza.
    Ta sama usługa co CLI `place fep zakoncz`."""
    _umowa(klient, csrf_sesji)
    umowa_id = _id_umowy(ustawienia)
    odp = klient.post(
        f"{URL}/fep",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "fep-start",
            "umowa_id": str(umowa_id),
            "od_dnia": "2026-11-01",
            "podstawa": "praca pod ziemią, wpis kadrowy",
        },
    )
    assert "Zapisano znacznik FEP" in odp.text, odp.text

    odp = klient.post(
        f"{URL}/fep-zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "fep-koniec-1",
            "umowa_id": str(umowa_id),
            "do_dnia": "",
        },
    )
    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT do_dnia FROM ubezpieczony_fep") == [(None,)]

    odp = klient.post(
        f"{URL}/fep-zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "fep-koniec-2",
            "umowa_id": str(umowa_id),
            "do_dnia": "2026-11-30",
        },
    )
    assert "Zakończono znacznik FEP w umowie nr" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT do_dnia FROM ubezpieczony_fep") == [("2026-11-30",)]


@pokrywa_mutacje("ustaw_znacznik_fep")
def test_znacznik_fep_ze_strony_zapisuje_wiersz_i_odmawia_bez_podstawy(klient, konto, csrf_sesji, ustawienia):
    """Znacznik FEP z formularza zapisuje dzień i podstawę w kartotece osoby; bez podstawy to odmowa bez wiersza.
    Ta sama usługa co CLI `place fep ustaw`."""
    _umowa(klient, csrf_sesji)
    umowa_id = _id_umowy(ustawienia)
    odp = klient.post(
        f"{URL}/fep",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "fep-1",
            "umowa_id": str(umowa_id),
            "od_dnia": "2026-11-15",
            "podstawa": "",
        },
    )
    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM ubezpieczony_fep") == [(0,)]

    odp = klient.post(
        f"{URL}/fep",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "fep-2",
            "umowa_id": str(umowa_id),
            "od_dnia": "2026-11-15",
            "podstawa": "praca pod ziemią, wpis kadrowy",
        },
    )
    assert "Zapisano znacznik FEP" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT od_dnia, podstawa FROM ubezpieczony_fep") == [
        ("2026-11-15", "praca pod ziemią, wpis kadrowy")
    ]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'znacznik_fep_ustawiony'"
    ) == [(1,)]


@pokrywa_mutacje("ustaw_zwolnienie_art21_umowy")
def test_zwolnienie_art21_ze_strony_zapisuje_odmawia_i_kasuje(klient, konto, csrf_sesji, ustawienia):
    """Pkt 152 z rokiem z oświadczenia zapisuje się w tabeli zwolnień; pkt 153 bez czworga dzieci to
    odmowa bez zmiany wiersza; „brak” kasuje zwolnienie. Ta sama usługa co CLI `place umowa zwolnienie`."""
    _umowa(klient, csrf_sesji)
    umowa_id = _id_umowy(ustawienia)
    odp = klient.post(
        f"{URL}/zwolnienie-art21",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "zw-1",
            "umowa_id": str(umowa_id),
            "rodzaj": "powrot_152",
            "data_oswiadczenia": "2026-01-05",
            "rok_od": "2026",
            "dzieci": "",
        },
    )
    assert "Zapisano zwolnienie" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT rodzaj, rok_od FROM umowa_zwolnienie_art21") == [("powrot_152", 2026)]

    odp = klient.post(
        f"{URL}/zwolnienie-art21",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "zw-2",
            "umowa_id": str(umowa_id),
            "rodzaj": "rodzina_153",
            "data_oswiadczenia": "2026-01-05",
            "rok_od": "",
            "dzieci": "3",
        },
    )
    assert "komunikat-blad" in odp.text and "co najmniej 4" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT rodzaj FROM umowa_zwolnienie_art21") == [("powrot_152",)]

    odp = klient.post(
        f"{URL}/zwolnienie-art21",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "zw-3",
            "umowa_id": str(umowa_id),
            "rodzaj": "brak",
            "data_oswiadczenia": "",
            "rok_od": "",
            "dzieci": "",
        },
    )
    assert "Skasowano zwolnienie" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM umowa_zwolnienie_art21") == [(0,)]


@pokrywa_mutacje("ustaw_zwolnienie_art21_umowy")
def test_zwolnienie_art21_a_b_a_z_jednego_ekranu_zostawia_a(klient, konto, csrf_sesji, ustawienia):
    """Zwolnienie pkt 152 z 2026, potem „brak”, potem znów pkt 152 z tą samą datą. Każda odpowiedź niesie nowy
    token pola `tok-zwolnienie-art21` (hx-swap-oob), więc kolejne wysłanie to nowa operacja. Zostaje jeden wiersz
    z pkt 152 i rokiem 2026; ekran po zapisie pokazuje wynik, nie „nic nie zapisano drugi raz”."""
    _umowa(klient, csrf_sesji)
    umowa_id = _id_umowy(ustawienia)
    token = TOKEN + "zw-aba-1"
    kroki = (
        ("powrot_152", "2026-01-05", "2026", "Zapisano zwolnienie"),
        ("brak", "", "", "Skasowano zwolnienie"),
        ("powrot_152", "2026-01-05", "2026", "Zapisano zwolnienie"),
    )
    for rodzaj, data, rok_od, oczekiwany in kroki:
        odp = klient.post(
            f"{URL}/zwolnienie-art21",
            data={
                "csrf": csrf_sesji,
                "token_operacji": token,
                "umowa_id": str(umowa_id),
                "rodzaj": rodzaj,
                "data_oswiadczenia": data,
                "rok_od": rok_od,
                "dzieci": "",
            },
        )
        assert odp.status_code == 200, odp.text
        assert oczekiwany in odp.text, odp.text
        nowy = re.search(r'id="tok-zwolnienie-art21" name="token_operacji" value="([^"]+)" hx-swap-oob', odp.text)
        assert nowy is not None and nowy.group(1) != token
        token = nowy.group(1)
    assert wiersze(ustawienia, "SELECT rodzaj, rok_od FROM umowa_zwolnienie_art21") == [("powrot_152", 2026)]


@pokrywa_mutacje("zapisz_znacznik_niepelnosprawnosci")
def test_znacznik_ze_strony_zapisuje_wiersz(klient, konto, csrf_sesji, ustawienia):
    """Znacznik z formularza strony idzie przez tę samą usługę co CLI i okno; puste „Do” to orzeczenie bez terminu."""
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/znacznik",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "znacznik",
            "pesel": PESEL,
            "stopien": "umiarkowany",
            "od": "2026-01-01",
            "do": "",
            "podstawa": "orzeczenie testowe",
        },
    )
    assert "Zapisano znacznik niepełnosprawności" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT stopien, od, do, podstawa FROM znacznik_niepelnosprawnosci") == [
        ("umiarkowany", "2026-01-01", None, "orzeczenie testowe")
    ]
    assert liczba_dziennika(ustawienia, "znacznik_niepelnosprawnosci_zapisany") == 1


def test_znacznik_ze_strony_bez_podstawy_odmawia_bez_zapisu(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/znacznik",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "znacznik-bez-podstawy",
            "pesel": PESEL,
            "stopien": "lekki",
            "od": "2026-01-01",
            "do": "",
            "podstawa": "",
        },
    )
    assert "Uzupełnij: podstawa." in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM znacznik_niepelnosprawnosci") == [(0,)]


@pokrywa_mutacje("ustaw_zfss_dobrowolny")
def test_zfss_dobrowolny_ze_strony_zapisuje_wybor(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{URL}/zfss-dobrowolny",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zfss-tak", "wlaczony": "tak"},
    )
    assert "Fundusz na wniosek pracodawcy: włączony." in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT dobrowolny FROM zfss_fundusz") == [(1,)]


def test_zfss_tak_nie_tak_z_tokenem_z_odpowiedzi_zapisuje_kazdy_wybor(klient, konto, csrf_sesji, ustawienia):
    """Tak, nie, tak na jednym formularzu. Po każdym zapisie odpowiedź niesie nowy token w polu `tok-zfss-dobrowolny`
    (hx-swap-oob), więc kolejne wysłanie to nowa operacja. Po „nie” w bazie ma być 0, a po trzecim „tak” 1. Bez
    podmiany pola drugie wysłanie idzie z tym samym tokenem Gdyby trzecie „tak” szło tokenem pierwszego wysłania, byłaby to powtórka z tym samym skrótem danych i w bazie zostałoby 0."""
    token = TOKEN + "zfss-sekwencja-1"
    for wybor, zapisane in (("tak", 1), ("nie", 0), ("tak", 1)):
        odp = klient.post(
            f"{URL}/zfss-dobrowolny",
            data={"csrf": csrf_sesji, "token_operacji": token, "wlaczony": wybor},
        )
        assert odp.status_code == 200, odp.text
        nowy = re.search(r'id="tok-zfss-dobrowolny" name="token_operacji" value="([^"]+)" hx-swap-oob', odp.text)
        assert nowy is not None and nowy.group(1) != token
        assert wiersze(ustawienia, "SELECT dobrowolny FROM zfss_fundusz") == [(zapisane,)]
        token = nowy.group(1)


def test_zestawienie_zfss_ze_strony_pokazuje_odpis(klient, konto, csrf_sesji, ustawienia):
    """Jeden etat, fundusz na wniosek: odpis 7848,60 x 37,5 % = 2943,23 zł (ta sama usługa co w CLI i oknie)."""
    _umowa(klient, csrf_sesji)
    klient.post(
        f"{URL}/zfss-dobrowolny",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zfss-zestaw-tak", "wlaczony": "tak"},
    )
    odp = klient.post(
        f"{URL}/zestawienie-zfss",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zestaw-zfss", "rok": "2026"},
    )
    assert "Odpis za 2026: 2943.23 zł" in odp.text, odp.text


def test_opis_pfron_strony_z_obowiazkiem_pisze_kwote_i_zastrzezenie():
    """30 etatów, jedna osoba w stopniu znacznym: strona pisze 3030 zł (0,8 etatu x 9317,01 x 40,65 %, zaokrąglone
    do złotych) i zastrzeżenie. Liczy usługa, strona tylko pisze jej wynik."""
    wplata = place_pfron.oblicz(
        okres="2026-12",
        etaty_zatrudnienia=Decimal("30"),
        etaty_niepelnosprawnych=Decimal("1"),
        dzien=date(2026, 12, 1),
        niepelnosprawni_ze_stopniem=1,
    )

    opis = trasa._opis_pfron_strona(wplata)

    assert opis.startswith("Wpłata za 2026-12: 3030 zł. ")
    assert " Zastrzeżenie: program liczy wskaźnik 6 %" in opis


def test_zestawienie_pfron_ze_strony_bez_obowiazku_pisze_powod(klient, konto, csrf_sesji, ustawienia):
    """Jedna osoba to za mało na obowiązek PFRON (art. 21 ust. 1): strona pisze powód, bez kwoty."""
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/zestawienie-pfron",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zestaw-pfron", "okres": "2026-12"},
    )
    assert "Brak obowiązku wpłaty" in odp.text, odp.text


def test_zestawienie_pfron_ze_strony_przekazuje_etaty_wylaczone(klient, konto, csrf_sesji, ustawienia):
    """Pole „Etaty osób wyłączonych” idzie do tej samej usługi co w CLI: zła liczba to odmowa, nie zignorowanie."""
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/zestawienie-pfron",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "zestaw-pfron-zle",
            "okres": "2026-12",
            "wylaczone_etaty": "dwa",
        },
    )
    assert "nie jest liczbą" in odp.text, odp.text


def test_zestawienie_pfron_drugie_wyslanie_z_tym_samym_tokenem_liczy_od_nowa(klient, konto, csrf_sesji, ustawienia):
    """Zestawienie to odczyt bez zapisu, więc drugie wysłanie z tym samym tokenem i innymi danymi nie oddaje
    wyniku pierwszego. Pierwsze wysłanie: jedna osoba, bez obowiązku wpłaty. Drugie: liczba etatów wyłączonych
    zła, więc odmowa z tego wysłania, a nie zapisany „Brak obowiązku wpłaty”."""
    _umowa(klient, csrf_sesji)
    token = TOKEN + "zestaw-pfron-dwa-razy"
    pierwszy = klient.post(
        f"{URL}/zestawienie-pfron",
        data={"csrf": csrf_sesji, "token_operacji": token, "okres": "2026-12"},
    )
    assert "Brak obowiązku wpłaty" in pierwszy.text, pierwszy.text

    drugi = klient.post(
        f"{URL}/zestawienie-pfron",
        data={
            "csrf": csrf_sesji,
            "token_operacji": token,
            "okres": "2026-12",
            "wylaczone_etaty": "dwa",
        },
    )
    assert "nie jest liczbą" in drugi.text, drugi.text
    assert "nic nie zapisano drugi raz" not in drugi.text


def test_zestawienie_zfss_drugie_wyslanie_z_tym_samym_tokenem_liczy_od_nowa(klient, konto, csrf_sesji, ustawienia):
    """Jak przy PFRON: ten sam token, rok 2026 daje odpis, a rok z literami daje odmowę z tego wysłania.
    Dawniej druga odpowiedź to był zapisany odpis za 2026 z dopiskiem o powtórce."""
    _umowa(klient, csrf_sesji)
    klient.post(
        f"{URL}/zfss-dobrowolny",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zfss-zestaw-tak", "wlaczony": "tak"},
    )
    token = TOKEN + "zestaw-zfss-dwa-razy"
    pierwszy = klient.post(
        f"{URL}/zestawienie-zfss",
        data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2026"},
    )
    assert "Odpis za 2026: 2943.23 zł." in pierwszy.text, pierwszy.text

    drugi = klient.post(
        f"{URL}/zestawienie-zfss",
        data={"csrf": csrf_sesji, "token_operacji": token, "rok": "dwa"},
    )
    assert "Rok to cztery cyfry." in drugi.text, drugi.text
    assert "Odpis za 2026" not in drugi.text
    assert "nic nie zapisano drugi raz" not in drugi.text


def test_wczytanie_danych_osoby_idzie_w_tresci_zadania_nie_w_adresie(klient, konto, csrf_sesji, ustawienia):
    """Zapisane dane osoby wczytuje się POST-em, z PESEL w treści żądania, a nie w adresie strony: adres
    trafia do historii przeglądarki. Stary adres z `?dane_pesel=` już nie wczytuje danych i nie pokazuje PESEL."""
    _umowa(klient, csrf_sesji)
    klient.post(
        f"{URL}/dane-osoby",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "dane-wczytaj", "pesel": PESEL, **DANE_OSOBY},
    )

    odp = klient.post(f"{URL}/wczytaj-dane", data={"csrf": csrf_sesji, "dane_pesel": PESEL})

    assert odp.status_code == 200, odp.text
    assert PESEL not in str(odp.request.url)
    assert 'name="nazwisko_rodowe" value="Testowa"' in odp.text

    stary = klient.get(URL, params={"dane_pesel": PESEL})
    assert stary.status_code == 200
    assert 'name="nazwisko_rodowe" value="Testowa"' not in stary.text
    assert PESEL not in stary.text


def _id_osoby(ustawienia) -> int:
    return int(wiersze(ustawienia, "SELECT ubezpieczony_id FROM umowa_placowa")[0][0])


@pokrywa_mutacje("zapisz_dane_zgloszenia_osoby")
def test_dane_wczytane_dla_innej_osoby_nie_zapisuja_sie_i_nie_kasuja_adresow(
    klient, konto, csrf_sesji, ustawienia
):
    """Dane wczytane dla osoby A nie zapisują się pod PESEL osoby B. Adresy B z kartoteki zostają: zapis odmawia
    przed wpisem. Przed poprawką puste pola adresów wysłane z `wczytano` osoby A kasowały zamieszkanie i korespondencję B."""
    _umowa(klient, csrf_sesji)
    _umowa(klient, csrf_sesji, token=TOKEN + "b", pesel=PESEL_STUDENTKA)
    adresy_b = {
        **DANE_OSOBY,
        "zamieszkanie_kod": "00-002",
        "zamieszkanie_miejscowosc": "Testowo",
        "zamieszkanie_gmina": "Gmina Testowa",
        "zamieszkanie_ulica": "Zamieszkania",
        "zamieszkanie_dom": "2",
        "korespondencja_kod": "00-003",
        "korespondencja_miejscowosc": "Testowo",
        "korespondencja_ulica": "Korespondencyjna",
        "korespondencja_dom": "3",
    }
    klient.post(
        f"{URL}/dane-osoby",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "dane-b", "pesel": PESEL_STUDENTKA, **adresy_b},
    )
    adresy_przed = wiersze(
        ustawienia,
        "SELECT zamieszkanie_kod, zamieszkanie_ulica, korespondencja_kod, korespondencja_ulica "
        "FROM ubezpieczony ORDER BY id DESC LIMIT 1",
    )
    assert all(adresy_przed[0]), "adresy osoby B nie zostały zapisane przed testem"

    odp = klient.post(
        f"{URL}/dane-osoby",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "dane-zla",
            "pesel": PESEL_STUDENTKA,
            "wczytano": PESEL,
            **DANE_OSOBY,
        },
    )

    assert "Dane wczytano dla innego PESEL, wczytaj je ponownie" in odp.text, odp.text
    assert wiersze(
        ustawienia,
        "SELECT zamieszkanie_kod, zamieszkanie_ulica, korespondencja_kod, korespondencja_ulica "
        "FROM ubezpieczony ORDER BY id DESC LIMIT 1",
    ) == adresy_przed


def _podstawa(klient, csrf, osoba_id, token=TOKEN + "pe", **zmiany):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "ubezpieczony_id": str(osoba_id),
        "miesiac_od": "2027-01",
        "miesiac_do": "",
        "bez_konca": "1",
        "kwota": "4950,00",
    }
    return klient.post(f"{URL}/podstawa-etatu", data={**dane, **zmiany})


@pokrywa_mutacje("zapisz_podstawe_etatu")
@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_podstawa_z_etatu_ze_strony_zapisuje_okno_i_dziennik(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    """Osoba z kartoteki płacowej dostaje podstawę z etatu na stronie: wiersz okna, wpis w dzienniku
    i ta sama usługa co CLI, na obu formach prawnych."""
    _umowa(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    odp = _podstawa(klient, csrf_sesji, osoba)
    assert "Zapisano podstawę z etatu" in odp.text, odp.text
    assert wiersze(
        ustawienia, "SELECT ubezpieczony_id, miesiac_od, miesiac_do, kwota FROM podstawa_etatu"
    ) == [(osoba, "2027-01", None, "4950.00")]
    assert liczba_dziennika(ustawienia, "podstawa_etatu_zapisana") == 1
    strona = klient.get(URL).text
    assert "Zapisz podstawę z etatu" in strona
    # Kwota ma stać w komórce wiersza tej osoby w tabeli „Podstawa z etatu”. Sama obecność napisu nie wystarcza:
    # ta sama kwota jest w podpowiedzi formularza (placeholder), więc asercja na całej stronie przechodzi bez tabeli.
    naglowek = ["Osoba", "Miesiąc od", "Miesiąc do", "Kwota za miesiąc (zł)"]
    tabele_podstaw = [t for t in tabele(strona) if t and t[0] == naglowek]
    assert len(tabele_podstaw) == 1, "tabela „Podstawa z etatu” z nagłówkiem nie istnieje"
    wiersze_tabeli = tabele_podstaw[0][1:]
    assert len(wiersze_tabeli) == 1 and wiersze_tabeli[0][1:] == ["2027-01", "nadal", formatuj_kwote(Decimal("4950.00"))]


@pokrywa_mutacje("zapisz_podstawe_etatu")
def test_podstawa_z_etatu_komunikat_podaje_zapisany_koniec_okna(klient, konto, csrf_sesji, ustawienia):
    """Okno od 2027-01 do 2027-03 zapisuje się z tym końcem, a komunikat go podaje. Wcześniej komunikat mówił
    tylko o początku, więc nie było widać, czy okno trwa. Bez poprawki asercja o „do 2027-03” jest czerwona."""
    _umowa(klient, csrf_sesji)
    odp = _podstawa(
        klient, csrf_sesji, _id_osoby(ustawienia), token=TOKEN + "pe-koniec",
        miesiac_od="2027-01", miesiac_do="2027-03", bez_konca="",
    )
    assert "Zapisano podstawę z etatu od 2027-01 do 2027-03" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT miesiac_do FROM podstawa_etatu") == [("2027-03",)]


def test_kartoteka_okno_podstawy_z_etatu_nie_zaznacza_trwa_z_gory(klient, konto, csrf_sesji, ustawienia):
    """C252#1 w kartotece: „Okno trwa (bez końca)” nie jest zaznaczone z góry, tak jak w profilach. Zaznaczone
    z góry zmusza do odznaczenia przy każdym wpisie miesiąca końca. Przed poprawką strona miała `checked`."""
    _umowa(klient, csrf_sesji)
    strona = klient.get(URL).text
    assert "/kartoteka-placowa/podstawa-etatu" in strona, "formularz podstawy z etatu nie jest na stronie"
    assert 'name="bez_konca" value="1" checked' not in strona


@pokrywa_mutacje("zapisz_podstawe_etatu")
def test_podstawa_z_etatu_bez_konca_bez_zaznaczenia_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    odp = _podstawa(klient, csrf_sesji, _id_osoby(ustawienia), token=TOKEN + "pe2", bez_konca="", miesiac_do="")
    assert "komunikat-blad" in odp.text and "Podaj miesiąc końca" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT id FROM podstawa_etatu") == []


@pokrywa_mutacje("zapisz_podstawe_etatu")
def test_podstawa_z_etatu_nakladajaca_sie_to_odmowa_bez_zapisu(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    _podstawa(klient, csrf_sesji, osoba, token=TOKEN + "pe3", miesiac_od="2026-07", miesiac_do="2026-12", bez_konca="", kwota="4806,00")
    odp = _podstawa(klient, csrf_sesji, osoba, token=TOKEN + "pe4", miesiac_od="2026-10")
    assert "komunikat-blad" in odp.text and "nachodzi" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT miesiac_od, miesiac_do FROM podstawa_etatu") == [("2026-07", "2026-12")]


@pokrywa_mutacje("zapisz_umowe_placowa")
def test_literowka_w_pesel_zwalnia_token_i_poprawka_zapisuje_umowe(klient, konto, csrf_sesji, ustawienia):
    """PESEL 90010100008: suma ważona pierwszych dziesięciu cyfr to 21, więc cyfra kontrolna to 9, a nie 8.
    Usługa odmawia przed zapisem. Odmowa zwalnia token: poprawiony PESEL 90010100009 wysłany tym samym tokenem
    zapisuje jedną umowę z id 1, a nie wraca odmowa pierwszej próby."""
    odp_pierwsza = _umowa(klient, csrf_sesji, pesel="90010100008")
    assert "PESEL ma błędną cyfrę kontrolną." in odp_pierwsza.text, odp_pierwsza.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM umowa_placowa") == [(0,)]

    odp_druga = _umowa(klient, csrf_sesji)
    assert "Zapisano umowę nr 1." in odp_druga.text, odp_druga.text
    assert "PESEL ma błędną" not in odp_druga.text
    assert wiersze(ustawienia, "SELECT id, ubezpieczony_id FROM umowa_placowa") == [(1, 1)]


def _zrob_wlascicielem(ustawienia, osoba: int) -> None:
    """Rozliczone miesiące liczą się tylko przy roli właściciela (`podatki.ubezpieczenie._rozliczone_osoby`),
    a kartoteka zakłada osobę jako pracownika. Zamknięcie z korektą DRA testuje się więc na właścicielu."""
    from eliczydlo.klienci import sesja as sesja_bazy

    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        conn.execute("UPDATE ubezpieczony SET rola = 'wlasciciel' WHERE id = ?", (osoba,))
        conn.commit()
    finally:
        conn.close()


def _wplata_skladki_za(ustawienia, okres: str) -> None:
    from eliczydlo.klienci import sesja as sesja_bazy

    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            data_wplaty=date(2027, 3, 10),
            okres=okres,
            kwota=Decimal("432.54"),
        )
        conn.commit()
    finally:
        conn.close()


@pokrywa_mutacje("zamknij_podstawe_etatu")
def test_zamknij_podstawe_etatu_ze_strony_bez_potwierdzenia_odmawia_a_z_potwierdzeniem_zapisuje(
    klient, konto, csrf_sesji, ustawienia
):
    """Osoba z kartoteki z oknem od 2027-01 i wpłaconym składką za 2027-03: zamknięcie na 2027-02 bez zaznaczonego
    potwierdzenia korekty DRA odmawia i nic nie zapisuje. Z zaznaczeniem przechodzi, komunikat wymienia 2027-03,
    a dziennik ma jeden wpis zamknięcia. Ta sama usługa co okno profilu i CLI. Poprawione wysłanie idzie z tym
    samym tokenem co odmowa (formularz kartoteki nie dostaje nowego), więc bez `odmowa_zwalnia_token` byłoby czerwone."""
    _umowa(klient, csrf_sesji)
    osoba = _id_osoby(ustawienia)
    _podstawa(klient, csrf_sesji, osoba, token=TOKEN + "z0")
    _zrob_wlascicielem(ustawienia, osoba)
    _wplata_skladki_za(ustawienia, "2027-03")

    odmowa = klient.post(
        f"{URL}/podstawa-etatu-zamknij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "z1",
            "ubezpieczony_id": str(osoba),
            "miesiac_do": "2027-02",
        },
    )
    assert "potwierdzenia korekty DRA" in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT miesiac_do FROM podstawa_etatu") == [(None,)]
    assert liczba_dziennika(ustawienia, "podstawa_etatu_zamknieta") == 0

    odp = klient.post(
        f"{URL}/podstawa-etatu-zamknij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "z1",
            "ubezpieczony_id": str(osoba),
            "miesiac_do": "2027-02",
            "potwierdzam_korekte_dra": "1",
        },
    )
    assert "Zamknięto podstawę z etatu" in odp.text, odp.text
    assert "Za miesiące 2027-03 trzeba złożyć korektę DRA" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT miesiac_do FROM podstawa_etatu") == [("2027-02",)]
    assert liczba_dziennika(ustawienia, "podstawa_etatu_zamknieta") == 1


def _znacznik_na_stronie(klient, csrf, token=TOKEN + "znacznik"):
    return klient.post(
        f"{URL}/znacznik",
        data={
            "csrf": csrf,
            "token_operacji": token,
            "pesel": PESEL,
            "stopien": "umiarkowany",
            "od": "2026-01-01",
            "do": "",
            "podstawa": "orzeczenie testowe",
        },
    )


@pokrywa_mutacje("zamknij_znacznik_niepelnosprawnosci")
def test_zamkniecie_znacznika_ze_strony_ustawia_koniec_i_odmawia_drugi_raz(klient, konto, csrf_sesji, ustawienia):
    """Znacznik bez końca (nr 1, bo to pierwszy wpis w bazie) zamknięty ostatnim dniem okna: wiersz ma koniec
    2026-06-30 i jeden wpis dziennika. Drugie zamknięcie tego samego znacznika odmawia i nic nie zmienia."""
    _umowa(klient, csrf_sesji)
    _znacznik_na_stronie(klient, csrf_sesji)
    strona = klient.get(URL)
    assert "Zamknij znacznik bez końca" in strona.text and PESEL not in strona.text

    odp = klient.post(
        f"{URL}/znacznik/zamknij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zamknij", "znacznik_id": "1", "do": "2026-06-30"},
    )
    assert "Zamknięto znacznik nr 1 ostatnim dniem 2026-06-30." in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT do FROM znacznik_niepelnosprawnosci") == [("2026-06-30",)]
    assert liczba_dziennika(ustawienia, "znacznik_niepelnosprawnosci_zamkniety") == 1

    odp_druga = klient.post(
        f"{URL}/znacznik/zamknij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "zamknij2", "znacznik_id": "1", "do": "2026-09-30"},
    )
    assert "ma już koniec (2026-06-30)" in odp_druga.text, odp_druga.text
    assert wiersze(ustawienia, "SELECT do FROM znacznik_niepelnosprawnosci") == [("2026-06-30",)]
    assert liczba_dziennika(ustawienia, "znacznik_niepelnosprawnosci_zamkniety") == 1


@pokrywa_mutacje("usun_znacznik_niepelnosprawnosci")
def test_usuniecie_blednego_znacznika_ze_strony_zostawia_slad(klient, konto, csrf_sesji, ustawienia):
    """Usunięcie znacznika nr 1: bez powodu odmowa i wiersz zostaje; z powodem w tabeli nie ma już wiersza,
    a dziennik ma jeden wpis usunięcia."""
    _umowa(klient, csrf_sesji)
    _znacznik_na_stronie(klient, csrf_sesji)
    odp_bez_powodu = klient.post(
        f"{URL}/znacznik/usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "usun-bez-powodu", "znacznik_id": "1", "powod": ""},
    )
    assert "Uzupełnij: powód usunięcia." in odp_bez_powodu.text, odp_bez_powodu.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM znacznik_niepelnosprawnosci") == [(1,)]

    odp = klient.post(
        f"{URL}/znacznik/usun",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "usun",
            "znacznik_id": "1",
            "powod": "wpisano z pomyłki",
        },
    )
    assert "Usunięto znacznik nr 1." in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM znacznik_niepelnosprawnosci") == [(0,)]
    assert liczba_dziennika(ustawienia, "znacznik_niepelnosprawnosci_usuniety") == 1


def _pola_formularza(html: str, akcja: str) -> dict[str, str]:
    """Pola formularza o tej akcji tak, jak wysłałaby je przeglądarka: pole tekstowe i ukryte z wartością,
    pole wyboru tylko gdy zaznaczone, lista z zaznaczoną opcją, a bez zaznaczenia pierwszą aktywną."""
    poczatek = html.index(f'action="{akcja}"')
    fragment = html[poczatek : html.index("</form>", poczatek)]
    pola: dict[str, str] = {}
    for znacznik in re.findall(r"<input\b[^>]*>", fragment):
        nazwa = re.search(r'name="([^"]+)"', znacznik)
        if nazwa is None or re.search(r'type="(submit|button)"', znacznik):
            continue
        if 'type="checkbox"' in znacznik and " checked" not in znacznik:
            continue
        wartosc = re.search(r'value="([^"]*)"', znacznik)
        pola[nazwa.group(1)] = wartosc.group(1) if wartosc else ""
    for lista in re.finditer(r"<select\b([^>]*)>(.*?)</select>", fragment, re.S):
        nazwa = re.search(r'name="([^"]+)"', lista.group(1))
        aktywne = [
            (wartosc, atrybuty)
            for wartosc, atrybuty in re.findall(r'<option value="([^"]*)"([^>]*)>', lista.group(2))
            if not re.search(r"\b(hidden|disabled)\b", atrybuty)
        ]
        zaznaczone = [wartosc for wartosc, atrybuty in aktywne if re.search(r"\bselected\b", atrybuty)]
        pola[nazwa.group(1)] = (zaznaczone or [aktywne[0][0]])[0]
    return pola


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_wyslana_z_formularza_nie_gubi_31c_oswiadczenia_ani_rezygnacji_z_ppk(
    klient, konto, csrf_sesji, ustawienia
):
    """Zlecenie z wnioskiem 31c, oświadczeniem o zbiegu z etatem z datą i rezygnacją z PPK. Korekta wysłana
    dokładnie wartościami odczytanymi z wypełnionego formularza nie zmienia żadnego pola wiersza umowy.
    Testy POST z ręcznymi danymi omijają formularz, więc ten test bierze pola z HTML, jak przeglądarka."""
    _umowa(
        klient, csrf_sesji, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", wymiar_etatu="",
        wniosek_31c="tak", oswiadczenie="zbieg_z_etatem", oswiadczenie_data="2026-03-01",
        ppk="nie_uczestniczy", ppk_rezygnacja="2026-06-30", pit2_platnikow="2",
    )
    przed = wiersze(ustawienia, "SELECT * FROM umowa_placowa")
    umowa_id = _id_umowy(ustawienia)

    html = klient.get(f"{URL}?skoryguj={umowa_id}").text
    pola = _pola_formularza(html, f"{URL}/skoryguj")
    assert pola["wniosek_31c"] == "tak"
    assert pola["oswiadczenie"] == "zbieg_z_etatem"
    assert pola["oswiadczenie_data"] == "2026-03-01"
    assert pola["ppk_rezygnacja"] == "2026-06-30"

    odp = klient.post(f"{URL}/skoryguj", data=pola)
    assert "Skorygowano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT * FROM umowa_placowa") == przed


def _zlecenie_z_kwota_600(klient, csrf):
    """Zlecenie z kwotą należności 600,00 dodane formularzem umowy, jak przez przeglądarkę."""
    return _umowa(
        klient, csrf, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", wymiar_etatu="",
        naleznosc_umowy="600,00",
    )


def _skoryguj_zlecenie(klient, csrf, umowa_id, token, **zmiany):
    """Korekta zlecenia z polami formularza korekty; kwota i odpowiedź „nieokreślona” jak w przeglądarce."""
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "umowa_id": str(umowa_id),
        "rodzaj": "umowa_zlecenia",
        "odplatnosc": "tak",
        "kod_tytulu": "041100",
        "kup": "procent20",
        "pit2": "tak",
        "pit2_platnikow": "1",
        "wniosek_31c": "nie",
        "ppk": "nie_uczestniczy",
        "obowiazuje_od": "2026-01-01",
        "obowiazuje_do": "",
    }
    return klient.post(f"{URL}/skoryguj", data={**dane, **zmiany})


_NALEZNOSC_W_BAZIE = "SELECT CAST(naleznosc_umowy AS REAL), naleznosc_nieokreslona FROM umowa_placowa"


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_zlecenia_pusta_kwota_i_nieokreslona_zapisuje_odpowiedz(klient, konto, csrf_sesji, ustawienia):
    """Puste pole kwoty i zaznaczone „nieokreślona” w korekcie: wiersz dostaje (None, 1), a kwota 600,00 znika."""
    _zlecenie_z_kwota_600(klient, csrf_sesji)
    umowa_id = _id_umowy(ustawienia)
    assert wiersze(ustawienia, _NALEZNOSC_W_BAZIE) == [(600.0, 0)]

    odp = _skoryguj_zlecenie(
        klient, csrf_sesji, umowa_id, TOKEN + "nieokreslona", naleznosc_umowy="", naleznosc_nieokreslona="1"
    )
    assert "Skorygowano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, _NALEZNOSC_W_BAZIE) == [(None, 1)]


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_zlecenia_kwota_i_nieokreslona_naraz_to_odmowa_bez_zmiany(klient, konto, csrf_sesji, ustawienia):
    """Kwota i zaznaczenie „nieokreślona” naraz to odmowa z komunikatem; wiersz umowy nie zmienia się."""
    _zlecenie_z_kwota_600(klient, csrf_sesji)
    umowa_id = _id_umowy(ustawienia)
    przed = wiersze(ustawienia, "SELECT * FROM umowa_placowa")

    odp = _skoryguj_zlecenie(
        klient, csrf_sesji, umowa_id, TOKEN + "oba", naleznosc_umowy="600,00", naleznosc_nieokreslona="1"
    )
    assert "komunikat-blad" in odp.text and "Oba naraz się wykluczają" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT * FROM umowa_placowa") == przed


@pokrywa_mutacje("skoryguj_umowe_placowa")
def test_korekta_zlecenia_nowa_kwota_zapisuje_sie(klient, konto, csrf_sesji, ustawienia):
    """Kwota 150,00 wpisana w korekcie zastępuje 600,00 w wierszu umowy."""
    _zlecenie_z_kwota_600(klient, csrf_sesji)
    umowa_id = _id_umowy(ustawienia)

    odp = _skoryguj_zlecenie(klient, csrf_sesji, umowa_id, TOKEN + "nowa", naleznosc_umowy="150,00")
    assert "Skorygowano umowę" in odp.text, odp.text
    assert wiersze(ustawienia, _NALEZNOSC_W_BAZIE) == [(150.0, 0)]
