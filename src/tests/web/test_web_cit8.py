"""Strona zeznania CIT-8 (`/cit/cit8`): odpowiedzi człowieka, odmowy i brak pliku przy odmowie.

Strona woła te same funkcje co CLI (`klienci.polecenia`). Test sprawdza to, co użytkownik
widzi, i to, co zostaje w bazie i na dysku. Spółka z o.o. (JDG nie ma tego ekranu)."""

from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import cit8_odpowiedzi
from eliczydlo.podatki.wzory_cit8 import wzor_dla_roku
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import cit8 as uslugi_cit8
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.ksiegi import PozycjaBilansuOtwarcia, PozycjaDekretu
from eliczydlo.web import operacje
from tests.conftest import kontekst_testowy, potwierdz_stawke_cit_testowo
from tests.web.dane_ekranow import ROK, liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.pomocnicze_miesiaca import TOKEN

SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])


TOKEN_DRUGI = "token-cit8-drugi-0123456789"


def _post(klient, csrf: str, sciezka: str, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": TOKEN, **pola})


@SPOLKA
def test_strona_bez_roku_pokazuje_wybor_roku_bez_pytan(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zaloguj(klient, zegar)
    odp = klient.get("/cit/cit8")
    assert odp.status_code == 200
    assert 'name="rok"' in odp.text
    assert "Odpowiedzi na pytania bez źródła" not in odp.text


@SPOLKA
def test_zly_rok_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zaloguj(klient, zegar)
    assert klient.get("/cit/cit8?rok=dwa").status_code == 400


@SPOLKA
@pokrywa_mutacje("odpowiedz_cit8")
def test_odpowiedz_zapisuje_sie_w_bazie_i_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/odpowiedz", rok="2026", pole="P_20", wartosc="2")
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit8_odpowiedz WHERE rok = 2026 AND pole = 'P_20' AND wartosc = '2'") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_odpowiedz_zapisana'") == 1


@SPOLKA
def test_nieznane_pole_odmowa_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/odpowiedz", rok="2026", pole="P_999", wartosc="2")
    assert odp.status_code == 409
    assert "Nieznane pole CIT-8" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit8_odpowiedz") == 0


@SPOLKA
@pokrywa_mutacje("zapisz_xml_cit8")
def test_eksport_bez_wzoru_odmawia_i_nie_zostawia_pliku(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/eksport", rok="2025")
    assert odp.status_code == 409
    assert "Program nie zna wzoru zeznania CIT-8 za rok 2025" in odp.text
    assert not list(ustawienia.cfg.sciezka("eksport").glob("*-cit8.xml"))
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'") == 0


@SPOLKA
@pokrywa_mutacje("zapisz_strate_cit8")
def test_strata_zapisuje_sie_w_bazie_i_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata WHERE rok_powstania = 2025 AND kwota_grosze = 3000000") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_zapisana'") == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_odliczenie_straty_zapisuje_sie_w_bazie(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    odp = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM cit_odliczenie_straty WHERE rok = 2026 AND kwota_grosze = 1500000 AND jednorazowe = 0",
    ) == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_jednorazowe_po_rocznym_przechodzi(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="12000000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="1000,00", jednorazowe="")
    odp = _post(
        klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2027", kwota="5000000,00",
        jednorazowe="tak", token_operacji=operacje.nowy_token(),
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM cit_odliczenie_straty WHERE rok = 2027 AND kwota_grosze = 500000000 AND jednorazowe = 1",
    ) == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_drugie_jednorazowe_odmowa_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="12000000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="5000000,00", jednorazowe="tak")
    odp = _post(
        klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2027", kwota="5000000,00",
        jednorazowe="tak", token_operacji=operacje.nowy_token(),
    )
    assert odp.status_code == 409
    assert "raz dla jednej straty" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_odliczenie_ponad_polowe_odmowa_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    odp = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,01", jednorazowe="")
    assert odp.status_code == 409
    assert "przekracza" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 0


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_powtorka_odliczenia_tym_samym_tokenem_nie_dubluje(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    pierwsze = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    powtorka = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    assert pierwsze.status_code == 200
    assert powtorka.status_code == 200
    assert "wcześniejszego zapisu tych samych danych" in powtorka.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_odliczona'") == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_drugie_odliczenie_za_ten_sam_rok_nowym_tokenem_odmowa(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    odp = _post(
        klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="",
        token_operacji=TOKEN_DRUGI,
    )
    assert odp.status_code == 409
    assert "ma już odliczenie za 2026" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1


@SPOLKA
@pokrywa_mutacje("zapisz_strate_cit8")
def test_powtorka_straty_nie_zapisuje_drugi_raz(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    powtorka = _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    assert powtorka.status_code == 200
    assert "wcześniejszego zapisu tych samych danych" in powtorka.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_zapisana'") == 1


@SPOLKA
@pokrywa_mutacje("odpowiedz_cit8")
def test_kazde_pytanie_ma_wlasny_token(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Jeden token na całą stronę zamknąłby po pierwszym zapisie resztę pytań jako „powtórkę”.
    csrf = zaloguj(klient, zegar)
    tresc = klient.get("/cit/cit8?rok=2026").text
    tokeny = re.findall(
        r'action="/cit/cit8/odpowiedz(?:\?okres=[0-9]{4}-[0-9]{2})">\s*<input type="hidden" name="csrf" value="[^"]*">\s*'
        r'<input type="hidden" name="token_operacji" value="([^"]+)">',
        tresc,
    )
    assert len(tokeny) == len(polecenia.ETYKIETY_ODPOWIEDZI_CIT8)
    assert len(set(tokeny)) == len(tokeny)
    # Skutek: pierwszy zapis tym tokenem zapisuje odpowiedź raz; powtórne wysłanie tego samego formularza
    # pokazuje wynik pierwszego (napis o wcześniejszym wysłaniu) i nie dopisuje wpisu do dziennika.
    # Tabela `cit8_odpowiedz` nie nadaje się do tego dowodu: upsert po (rok, pole) zostawia jeden wiersz
    # także wtedy, gdy zapis wykona się drugi raz.
    dane = {"csrf": csrf, "rok": "2026", "pole": "P_20", "wartosc": "2", "token_operacji": tokeny[0]}
    assert klient.post("/cit/cit8/odpowiedz", data=dane).status_code == 200
    powtorka = klient.post("/cit/cit8/odpowiedz", data=dane)
    assert powtorka.status_code == 200
    assert "wcześniejszego zapisu tych samych danych" in powtorka.text
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_odpowiedz_zapisana'"
    ) == 1


@SPOLKA
@pokrywa_mutacje("usun_odliczenie_straty_cit8")
def test_usuniecie_odliczenia_przez_strone_wymaga_napisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Usunięcie odliczenia CIT: bez pisemnego potwierdzenia odmowa (400), a z napisem usuwa wiersz."""
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1

    odp = _post(
        klient, csrf, "/cit/cit8/usun-odliczenie", rok_powstania="2025", rok="2026", potwierdzenie="tak"
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1

    odp = _post(
        klient, csrf, "/cit/cit8/usun-odliczenie", rok_powstania="2025", rok="2026",
        potwierdzenie="USUŃ ODLICZENIE CIT ZA 2026",
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_odliczenie_usuniete'") == 1


@SPOLKA
@pokrywa_mutacje("usun_strate_cit8")
def test_usuniecie_straty_przez_strone_wymaga_napisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Usunięcie straty CIT: bez napisu z rokiem powstania odmowa (400), a z nim usuwa wiersz i zapisuje dziennik."""
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata WHERE rok_powstania = 2025") == 1

    odp = _post(klient, csrf, "/cit/cit8/usun", rok_powstania="2025", rok="2026", potwierdzenie="tak")
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata WHERE rok_powstania = 2025") == 1

    odp = _post(
        klient, csrf, "/cit/cit8/usun", rok_powstania="2025", rok="2026", potwierdzenie="USUŃ STRATĘ CIT Z 2025",
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_usunieta'") == 1


_ODPOWIEDZI_NIE = {pole: "2" for pole in cit8_odpowiedzi.POLA_WYMAGANE_DO_EKSPORTU}
_ODPOWIEDZI_NIE.update({"blok_wolne": "1", "blok_doliczenia": "1", "blok_1994": "1"})


def _zeznanie_spolki_za_rok(ustawienia, conn) -> None:
    """Spółka za ROK: przychód 100 000 zł netto, koszt 60 000 zł netto, jak w
    `test_uslugi_cit8_eksport.spolka_2026`. Ręcznie: 100 000 - 60 000 = 40 000 zł dochodu,
    40 000 × 9 % = 3 600,00 zł podatku, zaliczek zero, brak strat."""
    start, koniec = date(ROK, 1, 1), date(ROK, 12, 31)
    cfg = ustawienia.cfg
    kontekst = kontekst_testowy(reason="zeznanie CIT-8 na stronie", nip=cfg.firma_nip)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=str(ROK), data_od=start, data_do=koniec
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=start)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=start,
        uchwala_data=date(ROK - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(ROK, 3, 10),
        data_zaksiegowania=date(ROK, 3, 10),
        opis="Sprzedaż usługi netto 100 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("123000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100000.00")),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=Decimal("23000.00")),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(ROK, 4, 5),
        data_zaksiegowania=date(ROK, 4, 5),
        opis="Koszt usługi obcej netto 60 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("60000.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("60000.00")),
        ],
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=start,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 poniżej limitu, protokół ZW nr 3/2026",
    )
    potwierdz_stawke_cit_testowo(conn, okres_id)
    for pole, wartosc in _ODPOWIEDZI_NIE.items():
        uslugi_cit8.odpowiedz(cfg, conn, kontekst=kontekst, rok=ROK, pole=pole, wartosc=wartosc)


@SPOLKA
@pokrywa_mutacje("zapisz_xml_cit8")
def test_eksport_za_rok_ze_strony_zapisuje_plik_pokazuje_skrot_i_wpis_w_dzienniku(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Eksport za ROK ze strony: plik XML na dysku, SHA-256 tego pliku na stronie, P_146 = 3600.00
    (40 000 zł × 9 %), jeden wpis `cit8_eksport` w dzienniku."""
    _zeznanie_spolki_za_rok(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/eksport", rok=str(ROK))
    assert odp.status_code == 200, odp.text
    xml = (ustawienia.cfg.sciezka("eksport") / f"{ROK}-cit8.xml").read_bytes()
    assert hashlib.sha256(xml).hexdigest() in odp.text
    assert f"{ROK}-cit8.xml" in odp.text
    ns = {"d": wzor_dla_roku(ROK).przestrzen_nazw}
    (podatek,) = etree.fromstring(xml).xpath("//d:PozycjeSzczegolowe/d:P_146", namespaces=ns)
    assert podatek.text == "3600.00"
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'") == 1


@SPOLKA
@pytest.mark.parametrize(
    ("kwota", "zapisow", "kwota_grosze", "komunikat"),
    [("25000,00", 2, 2500000, None), ("30000,00", 1, 3000000, "wcześniejszego zapisu tych samych danych")],
)
def test_strata_ten_sam_token_nowe_dane_to_kolejny_zapis_a_te_same_powtorka(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, kwota, zapisow, kwota_grosze, komunikat
):
    """Skrót danych wiąże wynik z formularzem: ten sam token z inną kwotą straty to kolejny zapis, a te same dane
    to powtórka, która nic nie zapisuje."""
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    drugi = _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota=kwota, rok="2026")
    assert drugi.status_code == 200, drugi.text
    if komunikat is not None:
        assert komunikat in drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata") == 1
    assert liczba(baza_ksiegowa, "SELECT kwota_grosze FROM cit_strata WHERE rok_powstania = 2025") == kwota_grosze
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_zapisana'") == zapisow


@SPOLKA
def test_odpowiedz_po_odmowie_wykonuje_poprawione_wysylanie_tym_samym_tokenem(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    csrf = zaloguj(klient, zegar)
    zla = _post(klient, csrf, "/cit/cit8/odpowiedz", rok="2026", pole="P_999", wartosc="2")
    assert zla.status_code == 409
    poprawna = _post(klient, csrf, "/cit/cit8/odpowiedz", rok="2026", pole="P_20", wartosc="2")
    assert poprawna.status_code == 200, poprawna.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit8_odpowiedz WHERE rok = 2026 AND pole = 'P_20'") == 1


@SPOLKA
def test_strata_po_odmowie_wykonuje_poprawione_wysylanie_tym_samym_tokenem(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    csrf = zaloguj(klient, zegar)
    zla = _post(klient, csrf, "/cit/cit8/strata", rok_powstania="1999", kwota="30000,00", rok="2026")
    assert zla.status_code == 409
    poprawna = _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    assert poprawna.status_code == 200, poprawna.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata WHERE rok_powstania = 2025 AND kwota_grosze = 3000000") == 1


@SPOLKA
def test_odliczenie_po_odmowie_wykonuje_poprawione_wysylanie_tym_samym_tokenem(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    zle = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,01", jednorazowe="")
    assert zle.status_code == 409
    assert "przekracza" in zle.text
    poprawne = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    assert poprawne.status_code == 200, poprawne.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1


@SPOLKA
def test_usuniecie_odliczenia_po_odmowie_wykonuje_poprawione_wysylanie_tym_samym_tokenem(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    zle = _post(
        klient, csrf, "/cit/cit8/usun-odliczenie", rok_powstania="2025", rok="2027",
        potwierdzenie="USUŃ ODLICZENIE CIT ZA 2027", token_operacji=TOKEN_DRUGI,
    )
    assert zle.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1
    poprawne = _post(
        klient, csrf, "/cit/cit8/usun-odliczenie", rok_powstania="2025", rok="2026",
        potwierdzenie="USUŃ ODLICZENIE CIT ZA 2026", token_operacji=TOKEN_DRUGI,
    )
    assert poprawne.status_code == 200, poprawne.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 0


@SPOLKA
def test_usuniecie_straty_po_odmowie_wykonuje_poprawione_wysylanie_tym_samym_tokenem(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    zle = _post(
        klient, csrf, "/cit/cit8/usun", rok_powstania="2024", rok="2026",
        potwierdzenie="USUŃ STRATĘ CIT Z 2024", token_operacji=TOKEN_DRUGI,
    )
    assert zle.status_code == 409
    assert "Brak straty za 2024" in zle.text
    poprawne = _post(
        klient, csrf, "/cit/cit8/usun", rok_powstania="2025", rok="2026",
        potwierdzenie="USUŃ STRATĘ CIT Z 2025", token_operacji=TOKEN_DRUGI,
    )
    assert poprawne.status_code == 200, poprawne.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata") == 0


@SPOLKA
def test_eksport_po_odmowie_nadpisania_wykonuje_poprawione_wysylanie_tym_samym_tokenem(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    _zeznanie_spolki_za_rok(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    pierwszy = _post(klient, csrf, "/cit/cit8/eksport", rok=str(ROK))
    assert pierwszy.status_code == 200, pierwszy.text
    zly = _post(klient, csrf, "/cit/cit8/eksport", rok=str(ROK), token_operacji=TOKEN_DRUGI)
    assert zly.status_code == 409
    assert "już istnieje" in zly.text
    poprawny = _post(klient, csrf, "/cit/cit8/eksport", rok=str(ROK), nadpisz="1", token_operacji=TOKEN_DRUGI)
    assert poprawny.status_code == 200, poprawny.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'") == 2
