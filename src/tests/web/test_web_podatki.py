"""Ekran „Podatki” (tor KPiR) na stronie: liczby widoku = te same funkcje
adaptera co okno i CLI `podatki …`, wydruki bajt w bajt jak plik zapisany
przez CLI, zapis i usunięcie wpłaty zostawiają skutek w bazie, a
ekran dla spółki to 404 i brak w menu.

MUTACJA-DOWOD: w `web/trasy/podatki.py::_widok_zaliczki`
pole `zaliczka_biezaca` podmienione na `zaliczka_narastajaco` → czerwony
`test_liczby_widoku_zgodne_z_adapterem`; po cofnięciu zielony.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.web.formaty import kwota, kwota_do_przelewu, kwota_lub_tekst
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import (
    OKRES,
    TOKEN,
    kontekst,
    liczba_dziennika,
    tekst_strony,
    uruchom_cli,
    wiersze,
    zasiej_przychod,
)
from tests.conftest import oznacz_profil_vat, zasiej_zbieg_tytulow


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Zaliczka i składka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)


def _wplata(csrf, **nadpisania):
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "rodzaj": "zaliczka_pit",
        "data_wplaty": "2026-10-15",
        "okres": OKRES,
        "kwota_wplaty": "100,50",
        "uwagi": "przelew testowy",
    }
    return {**dane, **nadpisania}


def test_liczby_widoku_zgodne_z_adapterem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Dwa miesiące przychodu i wpłata za sierpień: zaliczka narastająco i zaliczka do zapłaty za wrzesień
    # to RÓŻNE liczby, więc pomyłka jednej z drugą zmieni widok.
    oznacz_profil_vat(baza_ksiegowa)
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, okres="2026-08", kwota="5000.00")
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, rok_kompletny=True, z_remanentem_poczatkowym=False, kwota="3000.00")
    polecenia.zapisz_wplate(
        ustawienia.cfg, baza_ksiegowa, "zaliczka_pit", "2026-09-20", "2026-08", "50,00", "sierpień", kontekst=kontekst()
    )
    k = kontekst()
    zaliczka = polecenia.pobierz_dane_zaliczki(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=k)
    platnosci = polecenia.pobierz_dane_platnosci(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=k)
    skladka = polecenia.pobierz_dane_skladki_zdrowotnej(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=k)
    pit36l = polecenia.pobierz_dane_pit36l_roczny(ustawienia.cfg, baza_ksiegowa, 2026, kontekst=k)
    odp = klient.get(f"/podatki?okres={OKRES}&rok=2026")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    # Nagłówek zaliczki nie zakłada formy: PIT-36L jest tylko dla liniowego, a na skali zaliczka idzie na PIT-36.
    assert "Zaliczka PIT narastająco" in tekst
    assert "Zaliczka PIT-36L narastająco" not in tekst
    w = zaliczka.wynik
    assert w.przychod_narastajaco and kwota(w.przychod_narastajaco) in tekst
    assert w.zaliczka_biezaca != w.zaliczka_narastajaco, "dane testu muszą rozróżniać oba pola"
    for wartosc in (
        w.przychod_narastajaco,
        w.koszty_narastajaco,
        w.dochod_narastajaco,
        w.skladka_zdrowotna,
        w.skladka_zdrowotna_narastajaco,
        zaliczka.odliczenie_skladki_zdrowotnej,
        w.zaliczka_narastajaco,
        w.zaliczki_nalezne_wczesniej,
    ):
        assert kwota(wartosc) in tekst
    assert f"Zaliczka do zapłaty za {OKRES}: {kwota_do_przelewu(w.zaliczka_biezaca)} zł" in tekst
    assert zaliczka.skladki_spoleczne_wyjasnienie in tekst and zaliczka.zastrzezenie_zaliczki in tekst
    # Kwoty z usług (napisy `*` i liczby `*_dec`): strona formatuje liczby sama (separator tysięcy).
    assert f"Do zapłaty razem: {kwota_lub_tekst(platnosci.do_zaplaty_razem_dec, platnosci.do_zaplaty_razem)}" in tekst
    for z in platnosci.zobowiazania:
        assert z.nazwa in tekst and kwota_lub_tekst(z.kwota_dec, z.kwota) in tekst and z.termin_platnosci in tekst
    assert f"Składka do zapłaty: {kwota_do_przelewu(skladka.skladka_do_zaplaty_dec, skladka.skladka_do_zaplaty)} zł" in tekst
    for r in skladka.wyliczenie:
        assert r.etykieta in tekst and kwota_lub_tekst(r.wartosc_dec, r.wartosc) in tekst
    for m in skladka.miesiace:
        assert m.miesiac in tekst and kwota_lub_tekst(m.skladka_nalezna_dec, m.skladka_nalezna) in tekst
    assert f"{pit36l.kierunek_rozliczenia}: {kwota(pit36l.kwota_rozliczenia)}" in tekst
    for wartosc in (pit36l.przychod_roczny, pit36l.dochod_roczny, pit36l.podatek_nalezny_roczny):
        assert kwota(wartosc) in tekst


def test_karta_progi_pokazuje_os_i_terminy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Karta „Progi i terminy": te same `DaneOsiPodatkow` co okno i CLI.
    Asercje trzymają się rejestru reguł (limity znane na 2026) i statusów
    stabilnych wobec zegara maszyny, na której biegnie test — dzień odczytu
    adaptera jest `date.today()`."""
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, okres="2026-09", kwota="1234.56", rok_kompletny=True)
    odp = klient.get("/podatki?okres=2026-09&rok=2026&karta=progi")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    # `tekst_strony` obcina znaczniki, więc asercja trzyma się TREŚCI tabeli
    # (wiersz progu skali), nie atrybutów.
    assert "Próg skali podatkowej" in tekst
    assert "Progi i terminy" in tekst  # zakładka
    # Kwoty progów prosto z rejestru reguł na 2026, sformatowane TĄ SAMĄ
    # funkcją co strona (`kwota` wstawia wąską twardą spację tysięcy U+202F,
    # więc ręcznie wpisany zwykły odstęp w asercji nigdy nie złapie trafienia).
    # Bez profilu zdrowotna NIE dostaje limitu z rejestru: kwoty 14 100 nie ma w tabeli
    # progi (karta składki pokazuje ją osobno, więc asercja jest na tabeli, nie na stronie).
    assert kwota(Decimal("14100")) not in _tabela_progi(odp)
    assert "Brak profilu podatkowego obejmującego 1.12.2026" in _tabela_progi(odp)
    assert kwota(Decimal("240000")) in tekst  # limit zwolnienia z VAT (art. 113 ust. 1)
    assert "przed progiem" in tekst
    # Scenariusz nie zakłada profilu podatkowego na koniec roku: forma jest NIEZNANA, więc
    # pozycje formy mają powód, nie zgadniętą kwotę.
    assert "forma nieznana" in tekst
    assert "Brak profilu podatkowego obejmującego 1.12.2026" in tekst
    assert "RÓWNEGO tempa" in tekst  # założenie prognozy wprost
    # Bez formy nie liczy się dochód skali i daniny, więc nie ma zastrzeżenia
    # „Dolne oszacowanie”: strona nie pokazuje kwoty, której program nie policzył.
    assert "Dolne oszacowanie" not in tekst
    assert "Terminy z terminarza programu do 31.12.2026" in tekst


def _tabela_progi(odp) -> str:
    """HTML tabeli progi (`#tabela-progi`) od znacznika do końca tabeli. Asercje o kwotach
    i zastrzeżeniach biorą się z tej tabeli, nie z całej strony: karta składki i karta
    roczna mają własne kwoty tego samego limitu."""
    html = odp.text
    poczatek = html.index('id="tabela-progi"')
    return html[poczatek : html.index("</table>", poczatek)]


def _profil_liniowy_na_2026(baza_ksiegowa) -> None:
    """Wydruki liczą zaliczkę i składkę tylko z zapisanego profilu podatkowego;
    bez niego odmawiają, więc testy liczenia zakładają profil jawnie."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )
    baza_ksiegowa.commit()


def _profil_i_trzy_zamkniete_miesiace(ustawienia, baza_ksiegowa, forma: str) -> None:
    """Profil na koniec roku i trzy zamknięte miesiące po 20 000 zł: dochód z księgi 60 000 zł
    (dolne oszacowanie), tempo 20 000 zł miesięcznie, przekroczenie 120 000 zł wypada w lipcu."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania=forma,
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )
    baza_ksiegowa.commit()
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, okres="2026-01", kwota="20000.00")
    for okres in ("2026-02", "2026-03"):
        zasiej_przychod(
            ustawienia.cfg, baza_ksiegowa, okres=okres, kwota="20000.00", z_remanentem_poczatkowym=False
        )
    for okres in ("2026-01", "2026-02", "2026-03"):
        uslugi_kpir.zamknij_miesiac_i_eksportuj(ustawienia.cfg, baza_ksiegowa, okres, kontekst=kontekst())


def test_karta_progi_skala_pokazuje_dolne_oszacowanie_w_kolumnie_powodu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Zastrzeżenie „Dolne oszacowanie” ma być w kolumnie Powód tabeli progi, a status
    „przed progiem wg księgi”: profil skala, trzy zamknięte miesiące."""
    _profil_i_trzy_zamkniete_miesiace(ustawienia, baza_ksiegowa, "skala")
    odp = klient.get("/podatki?okres=2026-09&rok=2026&karta=progi")
    assert odp.status_code == 200
    tabela = _tabela_progi(odp)
    assert "przed progiem wg księgi" in tabela
    assert 'data-label="Powód">Dolne oszacowanie' in tabela


def test_karta_progi_liniowy_pokazuje_limit_zdrowotnej_i_dolne_oszacowanie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Profil liniowy: limit składki zdrowotnej 14 100 zł z rejestru jest w tabeli progi
    (zapas i „z 14 100,00 zł”), a danina z dochodem z księgi ma zastrzeżenie."""
    _profil_i_trzy_zamkniete_miesiace(ustawienia, baza_ksiegowa, "liniowy")
    odp = klient.get("/podatki?okres=2026-09&rok=2026&karta=progi")
    assert odp.status_code == 200
    tabela = _tabela_progi(odp)
    assert kwota(Decimal("14100")) in tabela
    assert 'data-label="Powód">Dolne oszacowanie' in tabela
    # W kolumnie zastrzeżenia daniny widoczne jest odjęcie składki zdrowotnej.
    assert "składkę zdrowotną" in tabela
    assert "art. 30h ust. 2 pkt 1" in tabela
    # Kwota prognozy na stronie: tempo z trzech miesięcy po 20 000 to 20 000, dochód z tempa na rok
    # to 240 000 (kolumna Prognoza, prognoza końca roku).
    assert f"prognoza końca roku {kwota(Decimal('240000'))}" in tabela


def test_karta_progi_rok_bez_wartosci_to_nieznane_z_powodem(klient, csrf_sesji):
    odp = klient.get("/podatki?okres=2026-09&rok=2090&karta=progi")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "nieznany" in tekst
    assert "2090" in tekst


def test_zrodla_regul_skladki_sa_na_stronie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    oznacz_profil_vat(baza_ksiegowa)
    skladka = polecenia.pobierz_dane_skladki_zdrowotnej(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    z_kluczem = [r for r in skladka.wyliczenie if r.klucz]
    assert z_kluczem
    reguly = polecenia.pobierz_regule_obowiazujaca(
        ustawienia.cfg, baza_ksiegowa, z_kluczem[0].klucz, OKRES, kontekst=kontekst()
    )
    assert reguly
    tekst = tekst_strony(klient.get(f"/podatki?okres={OKRES}"))
    for regula in reguly:
        assert regula.zrodlo in tekst and regula.opis_okresu in tekst


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ekran_podatkow_nie_istnieje_dla_ksiag_handlowych(klient, csrf_sesji):
    assert klient.get("/podatki").status_code == 404
    assert klient.post("/podatki/wplata", data=_wplata(csrf_sesji)).status_code == 404
    assert 'href="/podatki"' not in klient.get("/").text


def test_okres_i_rok_poza_zakresem_to_400(klient, csrf_sesji):
    assert klient.get("/podatki?okres=2026-13").status_code == 400
    assert klient.get("/podatki?okres=2026-09&rok=20xx").status_code == 400


def test_nieznana_karta_to_400_a_znane_dzialaja(klient, csrf_sesji):
    assert klient.get("/podatki?karta=nie-ma-takiej").status_code == 400
    assert klient.get("/podatki?karta=").status_code == 400
    for karta in ("zaliczki", "skladka", "progi", "roczne"):
        assert klient.get(f"/podatki?karta={karta}").status_code == 200


@pokrywa_mutacje("zapisz_wplate", "usun_wplate")
def test_zapis_i_usuniecie_wplaty_zostawiaja_wiersz_i_wpis_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(0,)]
    pierwszy = klient.post("/podatki/wplata", data=_wplata(csrf_sesji))
    drugi = klient.post("/podatki/wplata", data=_wplata(csrf_sesji))
    assert pierwszy.status_code == drugi.status_code == 200
    assert "Zapisano wpłatę" in pierwszy.text and "nic nie zapisano drugi raz" in drugi.text
    zapisane = wiersze(baza_ksiegowa, "SELECT id, rodzaj, data_wplaty, okres, kwota, uwagi FROM wplata")
    assert len(zapisane) == 1
    id_wplaty, rodzaj, data_wplaty, okres, kwota_zapisana, uwagi = zapisane[0]
    assert (rodzaj, data_wplaty, okres, uwagi) == ("zaliczka_pit", "2026-10-15", OKRES, "przelew testowy")
    assert "100.50" in kwota_zapisana.replace(",", ".")
    assert liczba_dziennika(baza_ksiegowa, "wplata_zapisana") == 1
    # Wpłata jest widoczna w ewidencji, a przycisk usunięcia niesie jej numer.
    strona = klient.get(f"/podatki?okres={OKRES}&rok=2026")
    assert "przelew testowy" in tekst_strony(strona)
    assert f'name="id_wplaty" value="{id_wplaty}"' in strona.text

    usuniecie = {"csrf": csrf_sesji, "token_operacji": TOKEN + "u", "id_wplaty": str(id_wplaty)}
    pierwsze = klient.post("/podatki/wplata/usun", data=usuniecie)
    drugie = klient.post("/podatki/wplata/usun", data=usuniecie)
    assert pierwsze.status_code == drugie.status_code == 200
    assert "Usunięto wpłatę" in pierwsze.text and "nic nie zapisano drugi raz" in drugie.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(0,)]
    assert liczba_dziennika(baza_ksiegowa, "wplata_usunieta") == 1
    assert "przelew testowy" not in klient.get(f"/podatki?okres={OKRES}&rok=2026").text


@pokrywa_mutacje("ustal_okres_wplaty_cit")
def test_okres_obrotowy_odmawia_wplaty_innej_niz_zaliczka_cit_i_nic_nie_zmienia(klient, csrf_sesji, baza_ksiegowa):
    """Okres obrotowy wskazuje się tylko zaliczce CIT. Wpłata PIT dostaje odmowę zę wskazaniem, a wiersz
    (`okres_obrotowy_id` pusty) i wpis w dzienniku zostają bez zmian."""
    assert klient.post("/podatki/wplata", data=_wplata(csrf_sesji)).status_code == 200
    (id_wplaty,) = wiersze(baza_ksiegowa, "SELECT id FROM wplata")[0]

    odp = klient.post(
        "/podatki/wplata/okres",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "o", "id_wplaty": str(id_wplaty), "okres_obrotowy": "1"},
    )
    assert odp.status_code == 200
    assert "tylko przy zaliczce CIT" in odp.text
    assert wiersze(baza_ksiegowa, "SELECT okres_obrotowy_id FROM wplata") == [(None,)]
    assert liczba_dziennika(baza_ksiegowa, "wplata_okres_ustalony") == 0


def test_usuniecie_wplaty_z_potwierdzeniem_usuwa_wiersz_a_plik_zostaje_w_rejestrze(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Wpłata z dołączonym potwierdzeniem znika jak każda inna (błędną kwotę trzeba wpisać od nowa), a plik zostaje
    w rejestrze dokumentów. Strona pokazuje ten sam komunikat co CLI i okno, bo wszystkie wołają `usun_wplate`."""
    potwierdzenie = ustawienia.cfg.sciezka("baza_danych").parent / "potwierdzenie.pdf"
    potwierdzenie.write_bytes(b"%PDF przelew")
    uslugi_podatki.zapisz_wplate(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst(), rodzaj="zaliczka_pit",
        data_tekst="2026-10-15", okres=OKRES, kwota_tekst="100,50", uwagi="przelew z plikiem",
        plik=potwierdzenie,
    )
    (id_wplaty,) = wiersze(baza_ksiegowa, "SELECT id FROM wplata")[0]

    odp = klient.post("/podatki/wplata/usun", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "id_wplaty": str(id_wplaty)})
    assert odp.status_code == 200
    assert "Usunięto wpłatę" in odp.text and "w rejestrze dokumentów" in odp.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(0,)]
    assert wiersze(baza_ksiegowa, "SELECT encja_typ, encja_id FROM dokument") == [(None, None)]
    assert liczba_dziennika(baza_ksiegowa, "wplata_usunieta") == 1


def test_zla_wplata_wraca_jako_odmowa_bez_wiersza_a_zly_ksztalt_to_400(klient, csrf_sesji, baza_ksiegowa):
    zla_kwota = klient.post("/podatki/wplata", data=_wplata(csrf_sesji, kwota_wplaty="abc"))
    # Odmowa domeny to zdanie po polsku (bez nazwy wyjątku), w komunikacie błędu.
    assert zla_kwota.status_code == 200 and "nie jest poprawną kwotą" in zla_kwota.text
    assert "Error" not in zla_kwota.text
    zla_data = klient.post("/podatki/wplata", data=_wplata(csrf_sesji, token_operacji=TOKEN + "d", data_wplaty="jutro"))
    assert zla_data.status_code == 200 and 'class="blad"' in zla_data.text and "Error" not in zla_data.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(0,)]
    assert klient.post("/podatki/wplata", data=_wplata(csrf_sesji, rodzaj="")).status_code == 400
    assert klient.post("/podatki/wplata/usun", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "id_wplaty": "x"}).status_code == 400
    zly_okres = {"csrf": csrf_sesji, "token_operacji": TOKEN, "id_wplaty": "x", "okres_obrotowy": "1"}
    assert klient.post("/podatki/wplata/okres", data=zly_okres).status_code == 400
    brak_okresu = {"csrf": csrf_sesji, "token_operacji": TOKEN, "id_wplaty": "1", "okres_obrotowy": ""}
    assert klient.post("/podatki/wplata/okres", data=brak_okresu).status_code == 400
    # Usunięcie nieistniejącej wpłaty to odmowa usługi, nie wyjątek strony.
    brak = klient.post("/podatki/wplata/usun", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "b", "id_wplaty": "99999"})
    assert brak.status_code == 200


@pytest.mark.parametrize(("kwota_drugi", "zapisow", "komunikat"), [
    ("200,00", 2, "Zapisano wpłatę"),
    ("100,50", 1, "nic nie zapisano drugi raz"),
])
def test_skrot_danych_wplaty_inne_dane_to_zapis_a_te_same_to_powtorka(
    klient, csrf_sesji, baza_ksiegowa, kwota_drugi, zapisow, komunikat
):
    assert klient.post("/podatki/wplata", data=_wplata(csrf_sesji)).status_code == 200
    drugi = klient.post("/podatki/wplata", data=_wplata(csrf_sesji, kwota_wplaty=kwota_drugi))
    assert drugi.status_code == 200
    assert komunikat in drugi.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(zapisow,)]


def test_odmowa_wplaty_zwalnia_token_i_poprawiona_kwota_sie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    """Zła kwota to odmowa bez wiersza. Poprawiona, wysłana tym samym tokenem, zapisuje jedną wpłatę, a jej
    powtórka nie dopisuje drugiej."""
    zla = klient.post("/podatki/wplata", data=_wplata(csrf_sesji, kwota_wplaty="abc"))
    assert "nie jest poprawną kwotą" in zla.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(0,)]
    dobra = klient.post("/podatki/wplata", data=_wplata(csrf_sesji))
    assert dobra.status_code == 200 and "Zapisano wpłatę" in dobra.text
    klient.post("/podatki/wplata", data=_wplata(csrf_sesji))
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(1,)]


def test_usuniecie_nieistniejacej_wplaty_zwalnia_token_i_to_samo_wyslanie_usuwa_wplate(klient, csrf_sesji, baza_ksiegowa):
    """Numer wpłaty jest w kluczu operacji, więc oba wysłania mają ten sam numer i ten sam token: najpierw wpłaty nr 1
    nie ma, potem jest. Bez zwolnienia tokenu drugie wysłanie oddałoby zapamiętaną odmowę."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "u2", "id_wplaty": "1"}
    brak = klient.post("/podatki/wplata/usun", data=dane)
    assert "Usunięto wpłatę" not in brak.text
    assert klient.post("/podatki/wplata", data=_wplata(csrf_sesji, token_operacji=TOKEN + "w")).status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT id FROM wplata") == [(1,)]
    odp = klient.post("/podatki/wplata/usun", data=dane)
    assert "Usunięto wpłatę" in odp.text, odp.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(0,)]


def test_okres_nieistniejacej_wplaty_zwalnia_token_i_to_samo_wyslanie_dochodzi_do_uslugi(
    klient, csrf_sesji, baza_ksiegowa
):
    """Oba wysłania mają ten sam numer wpłaty i ten sam token: najpierw wpłaty nr 1 nie ma, potem jest. Drugie dochodzi
    do usługi, która odmawia z innego powodu (JDG ma zaliczkę PIT, a okres wskazuje się tylko dla CIT). Bez zwolnienia
    tokenu wróciłaby zapamiętana odmowa „Nie ma wpłaty”."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "o2", "id_wplaty": "1", "okres_obrotowy": "1"}
    brak = klient.post("/podatki/wplata/okres", data=dane)
    assert "Nie ma wpłaty" in brak.text, brak.text
    assert klient.post("/podatki/wplata", data=_wplata(csrf_sesji, token_operacji=TOKEN + "w")).status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT id FROM wplata") == [(1,)]
    odp = klient.post("/podatki/wplata/okres", data=dane)
    assert "tylko przy zaliczce CIT" in odp.text, odp.text
    assert wiersze(baza_ksiegowa, "SELECT okres_obrotowy_id FROM wplata") == [(None,)]


def test_skladki_spoleczne_wlasciciela_sa_na_stronie_i_zapisuja_sie_jak_w_cli(klient, csrf_sesji, baza_ksiegowa):
    """Nowy rodzaj jest w wyborze strony (pole `rodzaj` z listy domeny) i zapis idzie tą samą
    usługą co CLI i okno: wiersz z kwotą w postaci dziesiętnej, a nie napisu z formularza."""
    strona = klient.get("/podatki")
    assert strona.status_code == 200
    assert 'value="skladki_spoleczne_wlasciciela"' in strona.text

    odp = klient.post(
        "/podatki/wplata",
        data=_wplata(
            csrf_sesji,
            rodzaj="skladki_spoleczne_wlasciciela",
            data_wplaty="2026-01-20",
            okres="2026-01",
            kwota_wplaty="1788,29",
            uwagi="ZUS styczeń",
        ),
    )
    assert odp.status_code == 200 and "Zapisano wpłatę" in odp.text
    assert wiersze(baza_ksiegowa, "SELECT rodzaj, okres, kwota FROM wplata") == [
        ("skladki_spoleczne_wlasciciela", "2026-01", "1788.29")
    ]


def _pobierz(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


@pokrywa_mutacje("zapisz_wydruk_zaliczki")
def test_wydruk_zaliczki_jest_bajt_w_bajt_taki_jak_z_cli(klient, csrf_sesji, ustawienia, podmiot_web, capsys, baza_ksiegowa):
    _profil_liniowy_na_2026(baza_ksiegowa)
    odp = _pobierz(klient, csrf_sesji, "/podatki/wydruk-zaliczki", miesiac=OKRES)
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"] and f"{OKRES}-zaliczka.md" in odp.headers["content-disposition"]
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "podatki", "zaliczka", "--miesiac", OKRES)
    assert kod == 0, wyjscie
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / f"{OKRES}-zaliczka.md"
    assert odp.content == plik.read_bytes()
    assert b"\r" not in odp.content


@pokrywa_mutacje("zapisz_wydruk_pit36l")
def test_wydruk_pit36l_jest_bajt_w_bajt_taki_jak_z_cli(klient, csrf_sesji, ustawienia, podmiot_web, capsys, baza_ksiegowa):
    _profil_liniowy_na_2026(baza_ksiegowa)
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, rok_kompletny=True)
    odp = _pobierz(klient, csrf_sesji, "/podatki/wydruk-pit36l", rok="2026")
    assert odp.status_code == 200 and "2026-pit36l.md" in odp.headers["content-disposition"]
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "podatki", "pit36l", "--rok", "2026")
    assert kod == 0, wyjscie
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.md"
    assert odp.content == plik.read_bytes()


@pokrywa_mutacje("zapisz_wydruk_skladki")
def test_wydruk_skladki_jest_bajt_w_bajt_taki_jak_z_cli(klient, csrf_sesji, ustawienia, podmiot_web, capsys, baza_ksiegowa):
    _profil_liniowy_na_2026(baza_ksiegowa)
    odp = _pobierz(klient, csrf_sesji, "/podatki/wydruk-skladki", miesiac=OKRES)
    assert odp.status_code == 200
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "podatki", "wydruk-skladki", "--miesiac", OKRES)
    assert kod == 0, wyjscie
    sciezka = Path(wyjscie.split(": ", 1)[1].strip())
    assert odp.content == sciezka.read_bytes()
    assert odp.headers["content-disposition"].count(sciezka.name) >= 1


def test_wydruk_zaliczki_bez_profilu_odmawia_409(klient, csrf_sesji):
    """Bez profilu podatkowego wydruk zaliczki nie zakłada formy liniowej:
    odmowa domeny jako 409 z komunikatem, bez pliku."""
    odp = _pobierz(klient, csrf_sesji, "/podatki/wydruk-zaliczki", miesiac=OKRES)

    assert odp.status_code == 409
    assert "Żaden profil podatkowy" in odp.text


def test_wydruk_ze_zlym_wejsciem_albo_odmowa_domeny(klient, csrf_sesji):
    assert _pobierz(klient, csrf_sesji, "/podatki/wydruk-zaliczki", miesiac="x").status_code == 400
    assert _pobierz(klient, csrf_sesji, "/podatki/wydruk-zaliczki").status_code == 400
    assert _pobierz(klient, csrf_sesji, "/podatki/wydruk-pit36l", rok="").status_code == 400
    assert _pobierz(klient, csrf_sesji, "/podatki/wydruk-pit36l", token="krotki", rok="2026").status_code == 400
    # Rok bez zakodowanych stawek: odmowa domeny jako 409 z treścią, nie 500.
    odp = _pobierz(klient, csrf_sesji, "/podatki/wydruk-zaliczki", miesiac="2090-01")
    assert odp.status_code == 409


def test_formularz_wplaty_przyjmuje_doplate_z_zeznania(klient, csrf_sesji, baza_ksiegowa):
    """Dopłata z zeznania jest w formularzu strony i zapisuje się z okresem RRRR-12;
    okres miesięczny odrzuca ją bez wiersza."""
    strona = klient.get(f"/podatki?okres={OKRES}&rok=2026")
    assert 'value="doplata_z_zeznania"' in strona.text

    zla = klient.post(
        "/podatki/wplata",
        data=_wplata(csrf_sesji, rodzaj="doplata_z_zeznania", okres="2026-08", kwota_wplaty="1234,56"),
    )
    assert zla.status_code == 200 and 'class="blad"' in zla.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(0,)]

    dobra = klient.post(
        "/podatki/wplata",
        data=_wplata(
            csrf_sesji,
            rodzaj="doplata_z_zeznania",
            okres="2026-12",
            data_wplaty="2027-04-20",
            kwota_wplaty="1234,56",
            token_operacji=TOKEN + "e",
        ),
    )
    assert dobra.status_code == 200 and "Zapisano wpłatę" in dobra.text
    assert wiersze(baza_ksiegowa, "SELECT rodzaj, okres FROM wplata") == [("doplata_z_zeznania", "2026-12")]


def test_poprawiona_wplata_po_odmowie_zapisuje_sie_tym_samym_tokenem(klient, csrf_sesji, baza_ksiegowa):
    """Odmowa sprzed zapisu (dopłata z zeznania w okresie miesięcznym) zwalnia token. Poprawiony formularz z tym
    samym tokenem zapisuje wpłatę. Bez zwolnienia dostawał starą odmowę i wpłaty nie było."""
    zla = klient.post(
        "/podatki/wplata",
        data=_wplata(csrf_sesji, rodzaj="doplata_z_zeznania", okres="2026-08", kwota_wplaty="1234,56"),
    )
    assert zla.status_code == 200 and 'class="blad"' in zla.text

    dobra = klient.post(
        "/podatki/wplata",
        data=_wplata(
            csrf_sesji,
            rodzaj="doplata_z_zeznania",
            okres="2026-12",
            data_wplaty="2027-04-20",
            kwota_wplaty="1234,56",
        ),
    )
    assert dobra.status_code == 200 and "Zapisano wpłatę" in dobra.text
    assert "nic nie zapisano drugi raz" not in dobra.text
    assert wiersze(baza_ksiegowa, "SELECT rodzaj, okres FROM wplata") == [("doplata_z_zeznania", "2026-12")]


@pokrywa_mutacje("ustal_okres_wplaty_cit")
def test_odmowa_wskazania_okresu_zwalnia_token_i_drugie_wyslanie_to_nowa_proba(klient, csrf_sesji, baza_ksiegowa):
    """Odmowa wskazania okresu (wpłata PIT nie jest zaliczką CIT) zwalnia token. Drugie wysłanie z tym samym
    tokenem i innym okresem to nowa próba, a nie powtórka starej odmowy."""
    assert klient.post("/podatki/wplata", data=_wplata(csrf_sesji)).status_code == 200
    (id_wplaty,) = wiersze(baza_ksiegowa, "SELECT id FROM wplata")[0]
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "o", "id_wplaty": str(id_wplaty)}

    pierwsza = klient.post("/podatki/wplata/okres", data={**dane, "okres_obrotowy": "1"})
    druga = klient.post("/podatki/wplata/okres", data={**dane, "okres_obrotowy": "2"})

    assert "tylko przy zaliczce CIT" in pierwsza.text and "tylko przy zaliczce CIT" in druga.text
    assert "nic nie zapisano drugi raz" not in druga.text


def test_zapis_doplaty_pokazuje_tytul_przelewu_wg_formy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Po zapisie dopłaty strona pokazuje tytuł przelewu z formularzem zależnym od formy na
    koniec roku (liniowy: PIT-36L, okres RRR), ten sam co CLI i okno."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )
    baza_ksiegowa.commit()
    dobra = klient.post(
        "/podatki/wplata",
        data=_wplata(
            csrf_sesji,
            rodzaj="doplata_z_zeznania",
            okres="2026-12",
            data_wplaty="2027-04-20",
            kwota_wplaty="1234,56",
            token_operacji=TOKEN + "t",
        ),
    )
    assert dobra.status_code == 200
    assert f"Tytuł przelewu dopłaty za 2026: PIT-36L 26R / NIP {ustawienia.cfg.firma_nip}." in dobra.text


def test_poprawiony_formularz_wplaty_po_odmowie_zapisuje_sie_tym_samym_tokenem(klient, csrf_sesji, baza_ksiegowa):
    """Odmowa domeny (kwota "abc") zwalnia token, więc poprawiony formularz bez odświeżania strony zapisuje wpłatę,
    a nie wraca stara odmowa. Oczekiwane: jeden wiersz, 100,50 zł."""
    odmowa = klient.post("/podatki/wplata", data=_wplata(csrf_sesji, kwota_wplaty="abc"))
    assert "nie jest poprawną kwotą" in odmowa.text

    poprawiona = klient.post("/podatki/wplata", data=_wplata(csrf_sesji))

    assert poprawiona.status_code == 200
    assert "nie jest poprawną kwotą" not in poprawiona.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(1,)]


def test_druga_wplata_z_tego_formularza_po_sukcesie_jest_nowym_zapisem(klient, csrf_sesji, baza_ksiegowa):
    """Klucz operacji obejmuje dane formularza: druga wpłata z tego formularza (inny rodzaj, data i kwota)
    to drugi wiersz, a nie powtórka pierwszego wyniku. Oczekiwane: dwa wiersze, składka 100,50 zł i zaliczka 50,00 zł."""
    pierwsza = klient.post("/podatki/wplata", data=_wplata(csrf_sesji, rodzaj="skladka_zdrowotna"))
    assert pierwsza.status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(1,)]

    druga = klient.post(
        "/podatki/wplata",
        data=_wplata(csrf_sesji, rodzaj="zaliczka_pit", data_wplaty="2026-10-20", kwota_wplaty="50,00"),
    )

    assert druga.status_code == 200
    assert "To wynik wcześniejszego wysłania" not in druga.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM wplata") == [(2,)]


def test_rodzaj_wplaty_nie_jest_zaznaczony_z_gory(klient, csrf_sesji):
    """Program nie zgaduje rodzaju wpłaty: żadna opcja formularza nie jest zaznaczona z góry (pierwsza
    opcja to składka zdrowotna, więc zaznaczona domyślnie zapisałaby ją bez pytania)."""
    tekst = klient.get("/podatki?karta=roczne").text

    assert 'name="rodzaj" value=' in tekst
    assert re.search(r'name="rodzaj"[^>]*\schecked', tekst) is None


def test_ekran_podatkow_nie_pokazuje_pola_okresu_obrotowego(klient, csrf_sesji, baza_ksiegowa):
    """Pole okresu obrotowego zaliczki CIT należy do ekranu CIT: zaliczkę CIT płaci tylko spółka z księgami
    handlowymi. Na ekranie Podatki dla JDG pole nie ma sensu, więc go tam nie ma. Na starym kodzie pole jest
    w formularzu wpłaty i tekst „Okres obrotowy” się pojawia."""
    odp = klient.get(f"/podatki?okres={OKRES}")
    assert odp.status_code == 200
    assert 'name="okres_obrotowy"' not in odp.text


@pokrywa_mutacje("zapisz_zwrot_nadplaty")
def test_zwrot_nadplaty_bez_nadplaty_odmawia_i_nic_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    """Za 2026-12 nie ma nadpłaty z kwotą, więc zwrot dostaje odmowę usługi: wiersz i wpis w dzienniku nie powstają,
    a komunikat jest ten sam co w oknie i w CLI. Przed poprawką trasy nie ma (404), asercja na odmowie pada."""
    odp = klient.post(
        "/podatki/zwrot-nadplaty",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "z",
            "rodzaj": "JPK_V7M",
            "okres": "2026-12",
            "data_zwrotu": "2027-03-02",
            "kwota_zwrotu": "500",
            "sposob": "zwrot",
        },
    )

    assert odp.status_code == 200
    assert "nie ma nadpłaty z kwotą" in odp.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM nadplata_zwrot") == [(0,)]
    assert liczba_dziennika(baza_ksiegowa, "nadplata_zwrot_odnotowany") == 0


@pokrywa_mutacje("usun_zwrot_nadplaty")
def test_usuniecie_nieistniejacego_zwrotu_odmawia(klient, csrf_sesji, baza_ksiegowa):
    """Usunięcie zwrotu, którego nie ma, to odmowa usługi z numerem, a nie błąd programu.
    Przed poprawką trasy nie ma (404), asercja na odmowie pada."""
    odp = klient.post(
        "/podatki/zwrot-nadplaty/usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "x", "id_zwrotu": "999"},
    )

    assert odp.status_code == 200
    assert "Nie ma zwrotu nadpłaty nr 999" in odp.text
    assert liczba_dziennika(baza_ksiegowa, "nadplata_zwrot_usuniety") == 0


def test_naglowek_zwrotow_nadplat_bez_roku(klient, csrf_sesji):
    """Lista zwrotów nie filtruje po roku, więc nagłówek nie podaje roku. Przed poprawką nagłówek to
    „Zwroty nadpłat VAT 2026”, a asercja `„Zwroty nadpłat VAT</h2>”` nie znajduje go."""
    strona = klient.get("/podatki?rok=2026")

    assert strona.status_code == 200
    assert "Zwroty nadpłat VAT</h2>" in strona.text
    assert "Zwroty nadpłat VAT 2026" not in strona.text
