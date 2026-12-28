"""Strona „Korespondencja z urzędem” (Ordynacja podatkowa): każdy zapis woła tę samą funkcję co CLI i okno.

Skutek sprawdzany w bazie. Terminy w odpowiedzi liczone ręcznie z przepisu (komentarze przy testach).
"""

from __future__ import annotations

import re

from tests.web.mapa_pokrycia import pokrywa_mutacje
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web import operacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, token_formularza, wiersze  # noqa: F401

EKRAN = "/korespondencja-urzedu"

_PISMO = {
    "organ": "Urząd Skarbowy testowy",
    "znak": "WSO.1",
    "sposob": "bezposrednio",
    "zdarzenie": "2027-03-10",
    "odebranie": "",
    "termin_rodzaj": "dni",
    "termin_liczba": "7",
}


def test_ekran_renderuje_wszystkie_cztery_rejestry(klient, konto, csrf_sesji):
    odp = klient.get(EKRAN)
    assert odp.status_code == 200
    for tekst in (
        "Pełnomocnictwa (art. 138a-138e Ordynacji)",
        "Interpretacje indywidualne (art. 14b-14o Ordynacji)",
        "Pisma od organu i do organu z terminem (art. 12, 144a, 150 Ordynacji)",
        "Schematy podatkowe MDR (art. 86b, 86c, 86j Ordynacji)",
    ):
        assert tekst in odp.text


def test_formularze_na_stronie_nie_powtarzaja_identyfikatorow_pol(klient, konto, csrf_sesji):
    """Pola każdego formularza mają id z prefiksem tego formularza. Bez prefiksu `wpis_id`, `organ`, `znak`
    i `data_uniewaznienia` powtarzały się w kilku formularzach, a etykieta wskazywała pole z innego formularza.
    Test zapisuje po jednym wpisie każdego rodzaju, żeby formularze warunkowe też się pokazały."""
    klient.post(
        f"{EKRAN}/pelnomocnictwo",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "rodzaj": "ksef",
            "pelnomocnik": "Anna Testowa", "zakres": "KSeF", "data_od": "2027-01-01", "data_do": "",
            "numer_crpo": "",
        },
    )
    _wniosek_15_01_2027(klient, csrf_sesji)
    _wezwanie_z_terminem(klient, csrf_sesji)
    klient.post(
        f"{EKRAN}/mdr/schemat",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "rola": "promotor",
            "zdarzenie": "2026-09-01", "podstawa": "",
        },
    )
    klient.post(
        f"{EKRAN}/mdr/stosowanie",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "koniec_okresu": "2026-12-31",
            "nsp": "NSP-1", "korzysc": "",
        },
    )

    strona = klient.get(EKRAN).text

    identyfikatory = re.findall(r'<(?:input|select|textarea)\b[^>]*\sid="([^"]+)"', strona)
    assert sorted({i for i in identyfikatory if identyfikatory.count(i) > 1}) == []
    for id_pola in ("pismo-organ", "odpowiedz-organ", "interpretacja-znak", "zmiana-interpretacji-wpis_id", "mdr-stosowanie-nsp"):
        assert f'id="{id_pola}"' in strona, id_pola


@pokrywa_mutacje("zapisz_pelnomocnictwo")
def test_pelnomocnictwo_zapisuje_wiersz_i_slad(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{EKRAN}/pelnomocnictwo",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "rodzaj": "ksef",
            "pelnomocnik": "Anna Testowa",
            "zakres": "KSeF",
            "data_od": "2027-01-01",
            "data_do": "",
            "numer_crpo": "",
        },
    )
    assert odp.status_code == 200 and "Zapisano pełnomocnictwo nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT rodzaj, pelnomocnik, data_od, data_do FROM pelnomocnictwo") == [
        ("ksef", "Anna Testowa", "2027-01-01", None)
    ]


@pokrywa_mutacje("zapisz_pelnomocnictwo")
def test_pelnomocnictwo_koniec_przed_poczatkiem_odmawia_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{EKRAN}/pelnomocnictwo",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "rodzaj": "ogolne",
            "pelnomocnik": "Anna",
            "zakres": "wszystko",
            "data_od": "2027-05-01",
            "data_do": "2027-04-30",
            "numer_crpo": "",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pelnomocnictwo") == [(0,)]


@pokrywa_mutacje("odwolaj_pelnomocnictwo")
def test_odwolanie_pelnomocnictwa_zapisuje_date(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{EKRAN}/pelnomocnictwo",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "rodzaj": "ogolne",
            "pelnomocnik": "Anna", "zakres": "wszystko", "data_od": "2027-01-01", "data_do": "",
            "numer_crpo": "",
        },
    )
    odp = klient.post(
        f"{EKRAN}/pelnomocnictwo/odwolaj",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_odwolania": "2027-06-30",
        },
    )
    assert odp.status_code == 200
    assert wiersze(ustawienia, "SELECT data_odwolania FROM pelnomocnictwo") == [("2027-06-30",)]


@pokrywa_mutacje("zapisz_interpretacje")
def test_wniosek_o_interpretacje_zapisuje_zlozenie(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{EKRAN}/interpretacja",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "znak": "DKIS-1",
            "zakres": "VAT", "data_zlozenia": "2027-01-15", "dni_wylaczone": "0",
        },
    )
    assert odp.status_code == 200 and "Zapisano wniosek o interpretację nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT znak, data_zlozenia, dni_wylaczone FROM interpretacja_indywidualna") == [
        ("DKIS-1", "2027-01-15", 0)
    ]


@pokrywa_mutacje("zapisz_doreczenie_interpretacji")
def test_doreczenie_interpretacji_zapisuje_date(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{EKRAN}/interpretacja",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "znak": "DKIS-1",
            "zakres": "VAT", "data_zlozenia": "2027-01-15", "dni_wylaczone": "0",
        },
    )
    odp = klient.post(
        f"{EKRAN}/interpretacja/doreczenie",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_doreczenia": "2027-02-01",
        },
    )
    assert odp.status_code == 200
    assert wiersze(ustawienia, "SELECT data_doreczenia FROM interpretacja_indywidualna") == [("2027-02-01",)]


@pokrywa_mutacje("zapisz_zmiane_interpretacji")
def test_zmiana_interpretacji_przed_milczeniem_odmawia(klient, konto, csrf_sesji, ustawienia):
    # Termin 15.04.2027. Bez wydania i doręczenia milczenia program nie zakłada, więc zmiana 15.04 jest odrzucana.
    # Po przyjęciu milczenia od 16.04.2027 zmiana przechodzi (test zmiany milczącej jest niżej).
    klient.post(
        f"{EKRAN}/interpretacja",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "znak": "DKIS-1",
            "zakres": "VAT", "data_zlozenia": "2027-01-15", "dni_wylaczone": "0",
        },
    )
    odp = klient.post(
        f"{EKRAN}/interpretacja/zmiana",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_zmiany": "2027-04-15", "rozliczenie": "kwartalne",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT data_zmiany FROM interpretacja_indywidualna") == [(None,)]


@pokrywa_mutacje("zapisz_pismo_organu")
def test_pismo_od_organu_z_terminem_zapisuje_wiersz(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{EKRAN}/pismo",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), **_PISMO},
    )
    assert odp.status_code == 200 and "Zapisano pismo od organu nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT kierunek, termin_rodzaj, termin_liczba FROM pismo_organu") == [
        ("od_organu", "dni", 7)
    ]


@pokrywa_mutacje("zapisz_pismo_organu")
def test_odpowiedz_na_wezwanie_bez_terminu_odmawia(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{EKRAN}/pismo",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), **{**_PISMO, "termin_rodzaj": "", "termin_liczba": ""}},
    )
    odp = klient.post(
        f"{EKRAN}/pismo/odpowiedz",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "odpowiedz_na": "1",
            "organ": "Urząd", "znak": "nasz", "sposob": "placowka", "nadanie": "2027-03-17", "dowod": "",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pismo_organu WHERE kierunek = 'do_organu'") == [(0,)]


@pokrywa_mutacje("zapisz_odbior_pisma")
def test_odbior_pisma_z_awizo_zapisuje_date(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{EKRAN}/pismo",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(),
            **{**_PISMO, "sposob": "awizo", "zdarzenie": "2027-02-01", "termin_rodzaj": "", "termin_liczba": ""},
        },
    )
    odp = klient.post(
        f"{EKRAN}/pismo/odbior",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1", "data_odebrania": "2027-02-09"},
    )
    assert odp.status_code == 200
    assert wiersze(ustawienia, "SELECT data_odebrania FROM pismo_organu") == [("2027-02-09",)]


@pokrywa_mutacje("zapisz_mdr_schemat")
def test_mdr_schemat_zapisuje_promotora(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{EKRAN}/mdr/schemat",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "rola": "promotor",
            "zdarzenie": "2026-10-01", "podstawa": "",
        },
    )
    assert odp.status_code == 200 and "Zapisano schemat podatkowy nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT rola, data_zdarzenia FROM mdr_informacja") == [("promotor", "2026-10-01")]


@pokrywa_mutacje("zapisz_mdr_otrzymano")
def test_mdr_otrzymano_uzupelnia_wpis_bez_daty(klient, konto, csrf_sesji, ustawienia):
    # Wpis sprzed migracji 0428: poinformowany bez daty. Strona wpisuje datę otrzymania, a termin 14 dni
    # (art. 86c § 5) pojawia się w tabeli: 10.05.2027 + 14 dni = 24.05.2027.
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        conn.execute(
            "INSERT INTO mdr_informacja (rodzaj, rola, podstawa, data_zdarzenia) "
            "VALUES ('schemat', 'korzystajacy', 'poinformowany_o_obowiazku', '2026-10-01')"
        )
        conn.commit()
    finally:
        conn.close()
    odp = klient.post(
        f"{EKRAN}/mdr/otrzymano",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_otrzymania": "2027-05-10",
        },
    )
    assert odp.status_code == 200 and "Zapisano datę otrzymania informacji MDR nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT otrzymano FROM mdr_informacja") == [("2027-05-10",)]
    assert '<td data-label="Termin">2027-05-24</td>' in klient.get(EKRAN).text


@pokrywa_mutacje("zapisz_mdr_otrzymano")
def test_mdr_otrzymano_dwa_kolejne_zapisy_z_innymi_danymi(klient, konto, csrf_sesji, ustawienia):
    # Dwa wpisy sprzed migracji 0428, obu brak daty otrzymania. Pierwszy zapis przeładowuje widok (HX-Refresh),
    # bo pozycja znika z listy braków. Drugi zapis bierze token z ponownie wczytanej strony, jak przeglądarka po
    # przeładowaniu, więc to nowa operacja, a nie powtórka pierwszego wyniku.
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        for _ in range(2):
            conn.execute(
                "INSERT INTO mdr_informacja (rodzaj, rola, podstawa, data_zdarzenia) "
                "VALUES ('schemat', 'korzystajacy', 'poinformowany_o_obowiazku', '2026-10-01')"
            )
        conn.commit()
    finally:
        conn.close()
    token_1 = token_formularza(klient.get(EKRAN).text, f"{EKRAN}/mdr/otrzymano")
    odp_1 = klient.post(
        f"{EKRAN}/mdr/otrzymano",
        data={"csrf": csrf_sesji, "token_operacji": token_1, "wpis_id": "1", "data_otrzymania": "2027-05-10"},
    )
    assert odp_1.status_code == 200 and "Zapisano datę otrzymania informacji MDR nr 1." in odp_1.text
    assert odp_1.headers.get("HX-Refresh") == "true"
    token_2 = token_formularza(klient.get(EKRAN).text, f"{EKRAN}/mdr/otrzymano")
    assert token_2 != token_1
    odp_2 = klient.post(
        f"{EKRAN}/mdr/otrzymano",
        data={"csrf": csrf_sesji, "token_operacji": token_2, "wpis_id": "2", "data_otrzymania": "2027-05-12"},
    )
    assert odp_2.status_code == 200 and "Zapisano datę otrzymania informacji MDR nr 2." in odp_2.text
    assert "nic nie zapisano drugi raz" not in odp_2.text
    assert wiersze(ustawienia, "SELECT id, otrzymano FROM mdr_informacja ORDER BY id") == [
        (1, "2027-05-10"), (2, "2027-05-12"),
    ]


@pokrywa_mutacje("zapisz_mdr_stosowanie")
def test_mdr_stosowanie_zapisuje_korzysc_z_przecinkiem(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{EKRAN}/mdr/stosowanie",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "koniec_okresu": "2026-12-31",
            "nsp": "NSP-123", "korzysc": "1500,5",
        },
    )
    assert odp.status_code == 200
    assert wiersze(ustawienia, "SELECT rok, nsp, korzysc FROM mdr_informacja") == [(2026, "NSP-123", "1500.50")]


@pokrywa_mutacje("zapisz_przekazanie_mdr")
def test_przekazanie_mdr_zapisuje_date(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{EKRAN}/mdr/stosowanie",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "koniec_okresu": "2026-12-31", "nsp": "NSP-1", "korzysc": ""},
    )
    odp = klient.post(
        f"{EKRAN}/mdr/przekaz",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1", "data_przekazania": "2027-04-20"},
    )
    assert odp.status_code == 200
    assert wiersze(ustawienia, "SELECT przekazano FROM mdr_informacja") == [("2027-04-20",)]


def test_zmiana_interpretacji_pyta_o_doreczenie_zgodnie_z_art_14m(klient, konto, csrf_sesji):
    # Art. 14m § 2 pkt 2 liczy ochronę od doręczenia zmienionej interpretacji, a nie od daty zmiany.
    klient.post(
        f"{EKRAN}/interpretacja",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "znak": "DKIS-1",
            "zakres": "VAT", "data_zlozenia": "2027-01-15", "dni_wylaczone": "0",
        },
    )
    odp = klient.get(EKRAN)
    assert odp.status_code == 200
    assert (
        "Data doręczenia zmienionej interpretacji, stwierdzenia wygaśnięcia albo doręczenia organowi "
        "odpisu orzeczenia (RRRR-MM-DD)"
    ) in odp.text
    assert "Data zmiany, wygaśnięcia" not in odp.text


def _wniosek_15_01_2027(klient, csrf_sesji) -> None:
    klient.post(
        f"{EKRAN}/interpretacja",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "znak": "DKIS-1",
            "zakres": "VAT", "data_zlozenia": "2027-01-15", "dni_wylaczone": "0",
        },
    )


@pokrywa_mutacje("zmien_dni_wylaczone")
def test_dni_wylaczone_dopisane_po_wezwaniu_przesuwaja_termin(klient, konto, csrf_sesji, ustawienia):
    # Wniosek 15.01.2027 bez dni: termin wydania 15.04.2027 (czw). Po wezwaniu do uzupełnienia dopisano
    # 21 dni z art. 139 § 4: 15.04.2027 + 21 dni = 06.05.2027 (czw). Starego terminu nie ma już na stronie.
    _wniosek_15_01_2027(klient, csrf_sesji)
    odp = klient.post(
        f"{EKRAN}/interpretacja/dni",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1", "dni_wylaczone": "21",
        },
    )
    assert odp.status_code == 200 and "Zapisano dni wyłączone wniosku nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT dni_wylaczone FROM interpretacja_indywidualna") == [(21,)]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'interpretacja_dni_wylaczone'"
    ) == [(1,)]
    strona = klient.get(EKRAN).text
    assert "2027-05-06" in strona and "2027-04-15" not in strona


@pokrywa_mutacje("zamknij_wniosek")
def test_milczaca_przyjeta_przed_terminem_odmawia_a_od_nastepnego_dnia_zapisuje(
    klient, konto, csrf_sesji, ustawienia
):
    # Termin wydania 15.04.2027 (czw). Interpretacja milcząca obowiązuje od 16.04.2027 (art. 14o § 1),
    # więc przyjęcie 15.04 jest odmową, a 16.04 zapisuje się.
    _wniosek_15_01_2027(klient, csrf_sesji)
    odp = klient.post(
        f"{EKRAN}/interpretacja/zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "zamkniecie": "przyjeta_milczaca", "data_zamkniecia": "2027-04-15",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT zamkniecie, data_zamkniecia FROM interpretacja_indywidualna") == [(None, None)]

    odp = klient.post(
        f"{EKRAN}/interpretacja/zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "zamkniecie": "przyjeta_milczaca", "data_zamkniecia": "2027-04-16",
        },
    )
    assert odp.status_code == 200 and "Zamknięto wniosek o interpretację nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT zamkniecie, data_zamkniecia FROM interpretacja_indywidualna") == [
        ("przyjeta_milczaca", "2027-04-16")
    ]


@pokrywa_mutacje("zamknij_wniosek")
def test_zamkniecie_bez_rozpatrzenia_pokazuje_sie_w_tabeli_zamiast_milczenia(klient, konto, csrf_sesji, ustawienia):
    # Wniosek 15.01.2027 bez wydania: strona mówi, że nie wiadomo, czy wydano, i nie zakłada milczenia.
    _wniosek_15_01_2027(klient, csrf_sesji)
    przed = klient.get(EKRAN).text
    assert "nie ustalono" in przed and "2027-04-16" not in przed
    klient.post(
        f"{EKRAN}/interpretacja/zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "zamkniecie": "bez_rozpatrzenia", "data_zamkniecia": "2027-02-01",
        },
    )
    # Skutek w bazie: zamknięcie zapisane w wierszu, a nie tylko w tabeli na stronie.
    assert wiersze(ustawienia, "SELECT zamkniecie, data_zamkniecia FROM interpretacja_indywidualna") == [
        ("bez_rozpatrzenia", "2027-02-01")
    ]
    # Po zamknięciu tabela pokazuje stan zamknięcia, a milcząca od nie dotyczy (zamknięcie jest ostateczne).
    po = klient.get(EKRAN).text
    assert "zamknięty: bez rozpatrzenia (art. 14g § 1) z dnia 2027-02-01" in po
    assert "nie ustalono" not in po and "2027-04-16" not in po


def test_wniosek_pokazuje_termin_oplaty_40_zl_w_tabeli(klient, konto, csrf_sesji, ustawienia):
    # Wniosek z 15.01.2027: opłata 40 zł w 7 dni od złożenia (art. 14f § 1 OP), czyli do 22.01.2027.
    _wniosek_15_01_2027(klient, csrf_sesji)
    strona = klient.get(EKRAN).text
    assert "Opłata 40 zł do" in strona
    assert "2027-01-22" in strona


def test_daty_w_formularzach_nie_sa_wpisane_z_gory(klient, konto, csrf_sesji, ustawienia):
    # Program nie zgaduje daty: pola dat w formularzach zaczynają się puste, a przeglądarka wymaga ich wpisania.
    _wniosek_15_01_2027(klient, csrf_sesji)
    strona = klient.get(EKRAN).text
    for nazwa in ("data_zlozenia", "data_doreczenia", "data_wydania", "data_zamkniecia"):
        assert f'name="{nazwa}" value=""' in strona


@pokrywa_mutacje("zamknij_wniosek")
def test_zamkniecie_bez_rozpatrzenia_zapisuje_powod_i_date(klient, konto, csrf_sesji, ustawienia):
    _wniosek_15_01_2027(klient, csrf_sesji)
    odp = klient.post(
        f"{EKRAN}/interpretacja/zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "zamkniecie": "bez_rozpatrzenia", "data_zamkniecia": "2027-02-01",
        },
    )
    assert odp.status_code == 200
    assert wiersze(ustawienia, "SELECT zamkniecie, data_zamkniecia FROM interpretacja_indywidualna") == [
        ("bez_rozpatrzenia", "2027-02-01")
    ]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'interpretacja_zamknieta'"
    ) == [(1,)]


@pokrywa_mutacje("zapisz_wydanie_interpretacji")
def test_wydanie_w_terminie_zdejmuje_milczenie_ze_strony(klient, konto, csrf_sesji, ustawienia):
    # Termin wydania 15.04.2027 (czw). Interpretacja wydana 10.04.2027 mieści się w terminie, więc po
    # doręczeniu z opóźnieniem nie staje się milcząca (art. 14d § 1, art. 14o § 1). Milczenie od 16.04 znika.
    _wniosek_15_01_2027(klient, csrf_sesji)
    odp = klient.post(
        f"{EKRAN}/interpretacja/wydanie",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1", "data_wydania": "2027-04-10"},
    )
    assert odp.status_code == 200 and "Zapisano wydanie interpretacji nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT data_wydania FROM interpretacja_indywidualna") == [("2027-04-10",)]
    strona = klient.get(EKRAN).text
    assert "2027-04-16" not in strona
    # Skutek w komórkach wiersza: data wydania w kolumnie „Wydana”, a milczenie „nie dotyczy”, nie „nie ustalono”.
    assert '<td data-label="Wydana">2027-04-10</td>' in strona
    assert '<td data-label="Milcząca od (art. 14o)">nie dotyczy</td>' in strona


@pokrywa_mutacje("zapisz_zmiane_interpretacji")
def test_zmiana_milczacej_bez_doreczenia_zapisuje_ochrone_na_stronie(klient, konto, csrf_sesji, ustawienia):
    # Interpretacja milcząca od 16.04.2027 (termin 15.04.2027), przyjęta przez zamknięcie. Zmiana 10.05.2027
    # przy rozliczeniu kwartalnym: ochrona do końca kwartału zmiany (30.06.2027) i kwartału następnego,
    # czyli do 30.09.2027 (art. 14m § 2 pkt 2). Bez przyjęcia milczenia program nie zakłada go sam.
    _wniosek_15_01_2027(klient, csrf_sesji)
    klient.post(
        f"{EKRAN}/interpretacja/zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "zamkniecie": "przyjeta_milczaca", "data_zamkniecia": "2027-04-16",
        },
    )
    odp = klient.post(
        f"{EKRAN}/interpretacja/zmiana",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_zmiany": "2027-05-10", "rozliczenie": "kwartalne",
        },
    )
    assert odp.status_code == 200 and "Zapisano zmianę interpretacji nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT data_zmiany, rozliczenie FROM interpretacja_indywidualna") == [
        ("2027-05-10", "kwartalne")
    ]
    assert "2027-09-30" in klient.get(EKRAN).text


def _wezwanie_z_terminem(klient, csrf_sesji) -> None:
    # Pismo doręczone 10.03.2027 z terminem 7 dni: termin odpowiedzi 17.03.2027.
    klient.post(f"{EKRAN}/pismo", data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), **_PISMO})


@pokrywa_mutacje("dopisz_dowod_otrzymania")
def test_dowod_otrzymania_dopisany_po_wyslaniu_zostaje_w_wierszu(klient, konto, csrf_sesji, ustawienia):
    # Odpowiedź e-doręczeniem nadana 12.03.2027, dowód otrzymania przyszedł 13.03. Dowód dopisuje się
    # później, bo przychodzi po wysłaniu (art. 12 § 6 pkt 1).
    _wezwanie_z_terminem(klient, csrf_sesji)
    klient.post(
        f"{EKRAN}/pismo/odpowiedz",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "odpowiedz_na": "1", "organ": "Urząd",
            "znak": "nasz", "sposob": "e_doreczenie", "nadanie": "2027-03-12", "dowod": "",
        },
    )
    assert wiersze(ustawienia, "SELECT dowod_otrzymania FROM pismo_organu WHERE id = 2") == [(None,)]
    odp = klient.post(
        f"{EKRAN}/pismo/dowod",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "2", "data_dowodu": "2027-03-13"},
    )
    assert odp.status_code == 200 and "Dopisano dowód otrzymania do pisma nr 2." in odp.text
    assert wiersze(ustawienia, "SELECT dowod_otrzymania FROM pismo_organu WHERE id = 2") == [("2027-03-13",)]


@pokrywa_mutacje("uniewaznij_wpis")
def test_uniewaznienie_zostawia_wpis_z_powodem_i_odmawia_drugi_raz(klient, konto, csrf_sesji, ustawienia):
    _wezwanie_z_terminem(klient, csrf_sesji)
    odp = klient.post(
        f"{EKRAN}/pismo/uniewaznij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_uniewaznienia": "2027-03-11", "powod": "literówka w dacie awiza",
        },
    )
    assert odp.status_code == 200 and "Unieważniono wpis nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT uniewazniono, powod_uniewazniania FROM pismo_organu") == [
        ("2027-03-11", "literówka w dacie awiza")
    ]
    assert "unieważnione 2027-03-11" in klient.get(EKRAN).text
    odp = klient.post(
        f"{EKRAN}/pismo/uniewaznij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_uniewaznienia": "2027-03-12", "powod": "ponownie",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT uniewazniono FROM pismo_organu") == [("2027-03-11",)]


@pokrywa_mutacje("zalatw_pismo")
def test_zalatwienie_bez_odpowiedzi_zapisuje_powod_i_odmawia_drugi_raz(klient, konto, csrf_sesji, ustawienia):
    _wezwanie_z_terminem(klient, csrf_sesji)
    odp = klient.post(
        f"{EKRAN}/pismo/zalatw",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_zalatwienia": "2027-03-12", "powod": "korekta deklaracji VAT-7",
        },
    )
    assert odp.status_code == 200 and "Oznaczono jako załatwione pismo nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT zalatwione, powod_zalatwienia FROM pismo_organu") == [
        ("2027-03-12", "korekta deklaracji VAT-7")
    ]
    assert "załatwione 2027-03-12" in klient.get(EKRAN).text
    odp = klient.post(
        f"{EKRAN}/pismo/zalatw",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_zalatwienia": "2027-03-13", "powod": "ponownie",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT zalatwione FROM pismo_organu") == [("2027-03-12",)]


@pokrywa_mutacje("uniewaznij_wpis")
def test_uniewaznienie_pelnomocnictwa_zostaje_na_liscie_z_oznaczeniem(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{EKRAN}/pelnomocnictwo",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "rodzaj": "ksef",
            "pelnomocnik": "Anna Testowa", "zakres": "KSeF", "data_od": "2026-01-01", "data_do": "",
            "numer_crpo": "",
        },
    )
    assert '<td data-label="Działa dziś">tak</td>' in klient.get(EKRAN).text
    odp = klient.post(
        f"{EKRAN}/pelnomocnictwo/uniewaznij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_uniewaznienia": "2027-02-01", "powod": "zły pełnomocnik",
        },
    )
    assert odp.status_code == 200 and "Unieważniono wpis nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT uniewazniono, powod_uniewazniania FROM pelnomocnictwo") == [
        ("2027-02-01", "zły pełnomocnik")
    ]
    assert liczba_dziennika(ustawienia, "pelnomocnictwo_uniewazniono") == 1
    # Wpis zostaje na liście z oznaczeniem i nie działa już dziś.
    strona = klient.get(EKRAN).text
    assert "Anna Testowa" in strona and "unieważniono 2027-02-01: zły pełnomocnik" in strona
    assert '<td data-label="Działa dziś">nie</td>' in strona
    odp = klient.post(
        f"{EKRAN}/pelnomocnictwo/uniewaznij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_uniewaznienia": "2027-02-02", "powod": "ponownie",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT uniewazniono FROM pelnomocnictwo") == [("2027-02-01",)]


@pokrywa_mutacje("uniewaznij_wpis")
def test_uniewaznienie_wniosku_blokuje_dalsze_wpisy(klient, konto, csrf_sesji, ustawienia):
    _wniosek_15_01_2027(klient, csrf_sesji)
    odp = klient.post(
        f"{EKRAN}/interpretacja/uniewaznij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_uniewaznienia": "2027-02-02", "powod": "literówka w znaku",
        },
    )
    assert odp.status_code == 200 and "Unieważniono wpis nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT uniewazniono, powod_uniewazniania FROM interpretacja_indywidualna") == [
        ("2027-02-02", "literówka w znaku")
    ]
    assert "unieważniony 2027-02-02" in klient.get(EKRAN).text
    # Unieważniony wniosek nie przyjmuje wydania: wpis zostaje w bazie bez zmian.
    odp = klient.post(
        f"{EKRAN}/interpretacja/wydanie",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_wydania": "2027-04-10",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT data_wydania FROM interpretacja_indywidualna") == [(None,)]


@pokrywa_mutacje("uniewaznij_wpis")
def test_uniewaznienie_informacji_mdr_zostaje_w_bazie(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        f"{EKRAN}/mdr/stosowanie",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "koniec_okresu": "2026-12-31",
            "nsp": "NSP-123", "korzysc": "",
        },
    )
    odp = klient.post(
        f"{EKRAN}/mdr/uniewaznij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_uniewaznienia": "2027-03-01", "powod": "zły NSP",
        },
    )
    assert odp.status_code == 200 and "Unieważniono wpis nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT uniewazniono, powod_uniewazniania FROM mdr_informacja") == [
        ("2027-03-01", "zły NSP")
    ]
    assert liczba_dziennika(ustawienia, "mdr_uniewazniono") == 1
    assert "unieważniono 2027-03-01: zły NSP" in klient.get(EKRAN).text


@pokrywa_mutacje("zapisz_pismo_organu")
def test_poprawione_pismo_tym_samym_tokenem_sie_zapisuje(klient, konto, csrf_sesji, ustawienia):
    # Termin „7 dni” to odmowa (liczba terminu musi być liczbą całkowitą), bez wiersza. Poprawka „7” wysłana
    # z tym samym tokenem zapisuje pismo: odmowa domeny zwalnia token, a nie zamyka go wynikiem.
    token = operacje.nowy_token()
    odp = klient.post(
        f"{EKRAN}/pismo",
        data={"csrf": csrf_sesji, "token_operacji": token, **{**_PISMO, "termin_liczba": "7 dni"}},
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pismo_organu") == [(0,)]

    odp = klient.post(f"{EKRAN}/pismo", data={"csrf": csrf_sesji, "token_operacji": token, **_PISMO})
    assert odp.status_code == 200 and "Zapisano pismo od organu nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT termin_rodzaj, termin_liczba FROM pismo_organu") == [("dni", 7)]


@pokrywa_mutacje("zapisz_zmiane_interpretacji")
def test_zmiana_przed_dniem_milczenia_po_zamknieciu_odmawia_a_w_dniu_milczenia_zapisuje(
    klient, konto, csrf_sesji, ustawienia
):
    # Wniosek 15.01.2027 przyjęty jako milczący od 16.04.2027 (art. 14o § 1). Zmiana 15.04.2027 jest przed tym
    # dniem i odmawia (`zmiana < milczaca`). Zmiana 16.04.2027 jest dniem milczenia, więc przechodzi.
    _wniosek_15_01_2027(klient, csrf_sesji)
    klient.post(
        f"{EKRAN}/interpretacja/zamknij",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "zamkniecie": "przyjeta_milczaca", "data_zamkniecia": "2027-04-16",
        },
    )
    odp = klient.post(
        f"{EKRAN}/interpretacja/zmiana",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_zmiany": "2027-04-15", "rozliczenie": "kwartalne",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert "przed dniem, od którego obowiązuje milczenie (2027-04-16" in odp.text
    assert wiersze(ustawienia, "SELECT data_zmiany FROM interpretacja_indywidualna") == [(None,)]

    odp = klient.post(
        f"{EKRAN}/interpretacja/zmiana",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1",
            "data_zmiany": "2027-04-16", "rozliczenie": "kwartalne",
        },
    )
    assert odp.status_code == 200 and "Zapisano zmianę interpretacji nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT data_zmiany, rozliczenie FROM interpretacja_indywidualna") == [
        ("2027-04-16", "kwartalne")
    ]


@pokrywa_mutacje("zapisz_pismo_organu")
def test_pismo_z_terminem_pokazuje_doreczenie_i_termin_na_stronie(klient, konto, csrf_sesji, ustawienia):
    # Pismo bezpośrednio 10.03.2027, termin 7 dni: doręczone 10.03.2027, termin 17.03.2027 (środa, bez przesunięcia).
    _wezwanie_z_terminem(klient, csrf_sesji)
    assert wiersze(ustawienia, "SELECT sposob, data_zdarzenia FROM pismo_organu") == [("bezposrednio", "2027-03-10")]
    strona = klient.get(EKRAN).text
    assert '<td data-label="Doręczenie">2027-03-10</td>' in strona
    assert '<td data-label="Termin">2027-03-17</td>' in strona


@pokrywa_mutacje("zapisz_pismo_organu")
def test_awizo_bez_odebrania_doreczenie_po_14_dniach_i_termin_od_niego(klient, konto, csrf_sesji, ustawienia):
    # Awizo 01.02.2027 bez odebrania: doręczenie zastępcze z upływem 14 dni, czyli 15.02.2027 (poniedziałek).
    # Termin 7 dni od doręczenia: 22.02.2027 (poniedziałek).
    odp = klient.post(
        f"{EKRAN}/pismo",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(),
            **{**_PISMO, "sposob": "awizo", "zdarzenie": "2027-02-01"},
        },
    )
    assert odp.status_code == 200 and "Zapisano pismo od organu nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT sposob, data_zdarzenia FROM pismo_organu") == [("awizo", "2027-02-01")]
    strona = klient.get(EKRAN).text
    # Bez daty odbioru doręczenie jest zastępcze i tak jest opisane w tabeli.
    assert '<td data-label="Doręczenie">2027-02-15, zastępcze, brak daty odbioru</td>' in strona
    assert '<td data-label="Termin">2027-02-22</td>' in strona


@pokrywa_mutacje("zapisz_pismo_organu")
def test_odpowiedz_nadana_w_ostatnim_dniu_terminu_pokazuje_tak(klient, konto, csrf_sesji, ustawienia):
    # Termin z wezwania: 17.03.2027. Nadanie w placówce tego dnia zachowuje termin (art. 12 § 6 pkt 2).
    _wezwanie_z_terminem(klient, csrf_sesji)
    klient.post(
        f"{EKRAN}/pismo/odpowiedz",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "odpowiedz_na": "1",
            "organ": "Urząd", "znak": "nasz", "sposob": "placowka", "nadanie": "2027-03-17", "dowod": "",
        },
    )
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pismo_organu WHERE kierunek = 'do_organu'") == [(1,)]
    strona = klient.get(EKRAN).text
    assert '<td data-label="Termin zachowany">tak</td>' in strona
    assert '<td data-label="Termin zachowany">nie</td>' not in strona


@pokrywa_mutacje("zapisz_pismo_organu")
def test_odpowiedz_nadana_po_terminie_pokazuje_nie(klient, konto, csrf_sesji, ustawienia):
    # Termin z wezwania: 17.03.2027. Nadanie 18.03.2027 jest po terminie i zapisuje się z odpowiedzią „nie”.
    _wezwanie_z_terminem(klient, csrf_sesji)
    klient.post(
        f"{EKRAN}/pismo/odpowiedz",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "odpowiedz_na": "1",
            "organ": "Urząd", "znak": "nasz", "sposob": "placowka", "nadanie": "2027-03-18", "dowod": "",
        },
    )
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM pismo_organu WHERE kierunek = 'do_organu'") == [(1,)]
    strona = klient.get(EKRAN).text
    assert '<td data-label="Termin zachowany">nie</td>' in strona
    assert '<td data-label="Termin zachowany">tak</td>' not in strona


@pokrywa_mutacje("zapisz_mdr_schemat")
def test_mdr_pokazuje_terminy_schematu_i_stosowania(klient, konto, csrf_sesji, ustawienia):
    # MDR-1 (art. 86c § 1): zdarzenie 01.09.2026, 30 dni od dnia następnego: 01.10.2026 (czwartek).
    # MDR-3 (art. 86j § 1 pkt 2): koniec roku kalendarzowego 31.12.2026, czwarty miesiąc po nim: 30.04.2027 (piątek).
    klient.post(
        f"{EKRAN}/mdr/schemat",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "rola": "promotor",
            "zdarzenie": "2026-09-01", "podstawa": "",
        },
    )
    klient.post(
        f"{EKRAN}/mdr/stosowanie",
        data={
            "csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "koniec_okresu": "2026-12-31",
            "nsp": "NSP-1", "korzysc": "",
        },
    )
    assert wiersze(ustawienia, "SELECT rodzaj FROM mdr_informacja ORDER BY id") == [("schemat",), ("stosowanie",)]
    strona = klient.get(EKRAN).text
    assert '<td data-label="Termin">2026-10-01</td>' in strona
    assert '<td data-label="Termin">2027-04-30</td>' in strona
