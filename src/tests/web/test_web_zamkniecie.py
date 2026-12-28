"""Ekran „Zamknięcie” (krok 7) na stronie: widok = `pobierz_podsumowanie_
zamkniecia`; `domknij_miesiac` wymaga pisemnej frazy (`ZAMKNIJ RRRR-MM`,
księgi handlowe `DOMKNIJ RRRR-MM`) i tokenu, a skutek to wiersz w
`zamkniecie_miesiaca` i bajty w `dane/eksport/zamkniecia.csv` (KPiR) albo
wpis `rozliczenie_miesiac_domkniety` w dzienniku (księgi handlowe) — tor
wybiera adapter, nie strona.

MUTACJA-DOWOD: w `web/trasy/zamkniecie_krok7.py` usunięte
`sprawdz_potwierdzenie` → czerwone
`test_zamkniecie_bez_poprawnej_frazy_to_400_i_nic_sie_nie_zmienia`; po
cofnięciu zielone. Druga mutacja: trasa zamiast `polecenia.domknij_miesiac`
zwraca sam komunikat → czerwony
`test_zamkniecie_miesiaca_kpir_zostawia_wiersz_i_zamkniecia_csv` (komunikat
sukcesu bez wiersza w `zamkniecie_miesiaca` i bez `zamkniecia.csv`).
"""

from __future__ import annotations

import pytest

from dataclasses import replace
from datetime import date
from types import SimpleNamespace

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.web.formaty import kwota, kwota_lub_tekst
from tests.conftest import zasiej_zbieg_tytulow
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import OKRES, TOKEN, kontekst, liczba_dziennika, tekst_strony, uruchom_cli, wiersze, zasiej_przychod

@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Zaliczka i składka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)

def _zamknij(klient, csrf, fraza, token=TOKEN, okres=OKRES):
    return klient.post(
        "/zamkniecie/zamknij",
        data={"csrf": csrf, "token_operacji": token, "okres": okres, "potwierdzenie": fraza},
    )

@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_widok_zamkniecia_zgodny_z_adapterem(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    if forma_prawna == "jdg":
        zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
        # Tor JDG liczy razem z kwotą VAT — ta wymaga rozstrzygniętej
        # metody (tri-stan `jpk_kwartalny`), więc podatnik testowy dostaje
        # profil czynny miesięczny, zamiast sumy z myślnikiem.
        podatki_profil.zapisz(
            baza_ksiegowa,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1471",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )
        # P_39 września czeka na nadwyżkę z sierpnia, a deklaracji za sierpień w programie nie ma:
        # wpis zerem (jak `jpk nadwyzka-otwarcia --kwota 0`), bo program nie zgaduje.
        uslugi_jpk.ustaw_nadwyzke_otwarcia(ustawienia.cfg, baza_ksiegowa, OKRES, "0", kontekst=kontekst())
    pods = polecenia.pobierz_podsumowanie_zamkniecia(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    odp = klient.get(f"/zamkniecie?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    for krok in pods.lista_kontrolna:
        assert krok.nazwa in tekst and krok.status in tekst
    assert len(pods.kwoty_dec) == len(pods.kwoty)
    for (nazwa, kwota_tekst), liczba in zip(pods.kwoty, pods.kwoty_dec, strict=True):
        assert nazwa in tekst and kwota_lub_tekst(liczba, kwota_tekst) in tekst
    assert f"Razem: {kwota_lub_tekst(pods.razem, pods.razem_tekst)}" in tekst
    if forma_prawna == "jdg":
        # Kwota znana jest sformatowana przez stronę (separator tysięcy, `zł`), nie surowym napisem usługi.
        assert pods.razem is not None and kwota(pods.razem) in tekst
    for artefakt in pods.artefakty:
        assert artefakt.nazwa in tekst
    fraza = "DOMKNIJ" if forma_prawna == "sp_zoo" else "ZAMKNIJ"
    assert (f"{fraza} {OKRES}" in tekst) == pods.mozna_zamknac
    if not pods.mozna_zamknac:
        assert pods.powod_odmowy in tekst

def test_nieznane_kwoty_zamkniecia_zostaja_napisem_uslugi_a_nie_zerem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    okres = "2000-01"  # przed początkiem księgi: kwot nie ma, usługa daje „—”
    pods = polecenia.pobierz_podsumowanie_zamkniecia(ustawienia.cfg, baza_ksiegowa, okres, kontekst=kontekst())
    assert pods.poza_zakresem_ksiegi and pods.razem is None and set(pods.kwoty_dec) == {None}
    tekst = tekst_strony(klient.get(f"/zamkniecie?okres={okres}"))
    assert f"Razem: {pods.razem_tekst}" in tekst
    # Tabela kwot stoi przed „Razem:”, więc sprawdzamy całą sekcję „Kwoty miesiąca”, nie tekst po sumie.
    assert pods.kwoty and "Kwoty miesiąca" in tekst
    sekcja = tekst.split("Kwoty miesiąca", 1)[1].split("Razem:", 1)[0]
    assert "0,00" not in sekcja
    for nazwa, kwota_tekst in pods.kwoty:
        assert f"{nazwa} {kwota_tekst}" in sekcja

@pokrywa_mutacje("domknij_miesiac")
def test_zamkniecie_miesiaca_kpir_zostawia_wiersz_i_zamkniecia_csv(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca WHERE okres = ?", OKRES) == [(0,)]
    pierwszy = _zamknij(klient, csrf_sesji, f"ZAMKNIJ {OKRES}")
    drugi = _zamknij(klient, csrf_sesji, f"ZAMKNIJ {OKRES}")
    assert pierwszy.status_code == drugi.status_code == 200
    assert f"Miesiąc {OKRES} został zamknięty" in tekst_strony(pierwszy)
    assert "nic nie zapisano drugi raz" in drugi.text
    zamkniecia = wiersze(baza_ksiegowa, "SELECT okres, suma_kontrolna_kpir FROM zamkniecie_miesiaca")
    assert [z[0] for z in zamkniecia] == [OKRES] and "przychod=" in zamkniecia[0][1]
    eksport = (ustawienia.cfg.sciezka("eksport") / "zamkniecia.csv").read_text(encoding="utf-8")
    assert OKRES in eksport and zamkniecia[0][1] in eksport
    # Po zamknięciu ekran pokazuje stan, a ponowne zamknięcie innym tokenem to odmowa usługi bez drugiego wiersza.
    assert "zamknięty" in tekst_strony(klient.get(f"/zamkniecie?okres={OKRES}"))
    ponowne = _zamknij(klient, csrf_sesji, f"ZAMKNIJ {OKRES}", token=TOKEN + "x")
    assert ponowne.status_code == 200 and "jest już zamknięty" in ponowne.text
    assert "KpirError" not in ponowne.text
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == [(1,)]


@pokrywa_mutacje("domknij_miesiac")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_domkniecia_bez_okresu_zwalnia_token_i_ten_sam_formularz_sie_domyka(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, podmiot_web, capsys
):
    # Spółka bez otwartego okresu obrotowego: domknięcie odmawia przed zapisem i zwalnia token. Ten sam formularz
    # (ten sam miesiąc, ta sama fraza, ten sam token) ma się domknąć po otwarciu okresu, a nie oddać zapamiętaną odmowę.
    przed = liczba_dziennika(baza_ksiegowa, "rozliczenie_miesiac_domkniety")

    odmowa = _zamknij(klient, csrf_sesji, f"DOMKNIJ {OKRES}")

    assert odmowa.status_code == 200
    assert "Nie można zamknąć miesiąca" in odmowa.text and "RozliczenieError" not in odmowa.text
    assert liczba_dziennika(baza_ksiegowa, "rozliczenie_miesiac_domkniety") == przed

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "ksiegi", "okres", "otworz", "--nazwa", "2026", "--od", "2026-01-01", "--do", "2026-12-31"
    )
    uruchom_cli(podmiot_web, capsys, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2026-01-01")
    assert kod == 0, wyjscie

    poprawione = _zamknij(klient, csrf_sesji, f"DOMKNIJ {OKRES}")

    assert poprawione.status_code == 200
    assert "To NIE jest pieczęć" in tekst_strony(poprawione)
    assert liczba_dziennika(baza_ksiegowa, "rozliczenie_miesiac_domkniety") == przed + 1
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == [(0,)]

@pokrywa_mutacje("domknij_miesiac")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_domkniecie_miesiaca_ksiegi_handlowe_zostawia_wpis_w_dzienniku(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, podmiot_web, capsys
):
    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "ksiegi", "okres", "otworz", "--nazwa", "2026", "--od", "2026-01-01", "--do", "2026-12-31"
    )
    uruchom_cli(podmiot_web, capsys, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2026-01-01")
    assert kod == 0, wyjscie
    przed = liczba_dziennika(baza_ksiegowa, "rozliczenie_miesiac_domkniety")
    # Fraza KPiR nie pasuje do toru ksiąg handlowych.
    assert _zamknij(klient, csrf_sesji, f"ZAMKNIJ {OKRES}").status_code == 400
    odp = _zamknij(klient, csrf_sesji, f"DOMKNIJ {OKRES}")
    assert odp.status_code == 200
    assert "To NIE jest pieczęć" in tekst_strony(odp)
    assert liczba_dziennika(baza_ksiegowa, "rozliczenie_miesiac_domkniety") == przed + 1
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == [(0,)]
    assert not (ustawienia.cfg.sciezka("eksport") / "zamkniecia.csv").exists()

@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_zamkniecie_bez_poprawnej_frazy_to_400_i_nic_sie_nie_zmienia(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    przed = liczba_dziennika(baza_ksiegowa, "zamkniecie_miesiaca")
    for fraza in ("", "zamknij", f"ZAMKNIJ {OKRES} ", "ZAMKNIJ 2026-08", "OK"):
        if forma_prawna == "jdg" and fraza == f"ZAMKNIJ {OKRES} ":
            continue  # białe znaki na brzegach są obcinane przez `sprawdz_potwierdzenie`
        assert _zamknij(klient, csrf_sesji, fraza).status_code == 400, fraza
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == [(0,)]
    assert liczba_dziennika(baza_ksiegowa, "zamkniecie_miesiaca") == przed

@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zamkniecie_niegotowego_miesiaca_pokazuje_odmowe_bramki_i_nic_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Spółka bez otwartego okresu obrotowego: bramka kroku 7 odmawia, zanim cokolwiek się zapisze.
    pods = polecenia.pobierz_podsumowanie_zamkniecia(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    assert not pods.mozna_zamknac and pods.powod_odmowy
    przed = liczba_dziennika(baza_ksiegowa, "rozliczenie_miesiac_domkniety")
    odp = _zamknij(klient, csrf_sesji, f"DOMKNIJ {OKRES}")
    assert odp.status_code == 200
    assert "Nie można zamknąć miesiąca" in odp.text and "RozliczenieError" not in odp.text
    assert liczba_dziennika(baza_ksiegowa, "rozliczenie_miesiac_domkniety") == przed

def test_zly_okres_albo_token_zamkniecia_to_400(klient, csrf_sesji):
    assert _zamknij(klient, csrf_sesji, "ZAMKNIJ x", okres="x").status_code == 400
    assert _zamknij(klient, csrf_sesji, f"ZAMKNIJ {OKRES}", token="krotki").status_code == 400
    assert klient.post("/zamkniecie/zamknij", data={"csrf": csrf_sesji, "token_operacji": TOKEN}).status_code == 400

def test_furtka_kpir_nazywa_zamkniecie_i_mowi_o_otwarciu_miesiaca(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """Furtka w torze KPiR zamyka miesiąc: strona nazywa ją „Zamknij mimo ostrzeżeń” i przed przyciskiem podaje
    to samo ostrzeżenie co zwykłe zamknięcie. Zdanie o pieczęci i o otwarciu miesiąca (uwaga 5) zastępuje dawne
    “jest NIEODWRACALNE”, bo miesiąc da się otworzyć z powodem, dopóki rok nie jest zamknięty. Podsumowanie z furtką jest prawdziwym odczytem
    z podmienionymi polami blokad, bo miesiąc z duplikatem dokumentu buduje się w osobnym teście.

    MUTACJA-DOWOD: szablon z jednym napisem „Domknij mimo ostrzeżeń” i bez zdania o nieodwracalności czerwieni asercje."""
    prawdziwe = polecenia.pobierz_podsumowanie_zamkniecia(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    obchodzalny = SimpleNamespace(opis="Dwa dokumenty z tym samym numerem.")
    podmienione = replace(
        prawdziwe,
        mozna_zamknac=False,
        powod_odmowy="Ostrzeżenie: duplikat dokumentu.",
        furtka=True,
        problemy_obchodzalne=(obchodzalny,),
    )
    monkeypatch.setattr(polecenia, "pobierz_podsumowanie_zamkniecia", lambda *a, **k: podmienione)
    tekst = tekst_strony(klient.get(f"/zamkniecie?okres={OKRES}"))
    assert "Zamknij mimo ostrzeżeń" in tekst
    assert "Domknij mimo ostrzeżeń" not in tekst
    assert f"Zamknięcie miesiąca {OKRES} pieczętuje księgę i blokuje dalszą edycję jego wpisów." in tekst
    assert "Miesiąc otwiera się z powodem" in tekst


def test_pobranie_artefaktu_oddaje_plik_z_adaptera_a_nie_z_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    pods = polecenia.pobierz_podsumowanie_zamkniecia(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    gotowe = [(i, a) for i, a in enumerate(pods.artefakty) if a.gotowy]
    assert gotowe, "po zasianiu księgi eksport KPiR powinien istnieć"
    indeks, artefakt = gotowe[0]
    from pathlib import Path

    odp = klient.post(
        "/zamkniecie/pobierz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres": OKRES, "indeks": str(indeks)},
    )
    assert odp.status_code == 200
    assert odp.content == Path(artefakt.sciezka).read_bytes()
    assert "attachment" in odp.headers["content-disposition"]
    poza = klient.post(
        "/zamkniecie/pobierz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres": OKRES, "indeks": "999"},
    )
    assert poza.status_code == 404
    assert klient.post(
        "/zamkniecie/pobierz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres": OKRES, "indeks": "../../etc/passwd"},
    ).status_code == 400
