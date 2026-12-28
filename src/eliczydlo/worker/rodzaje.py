"""Zamknięta mapa: rodzaj zadania kolejki -> adapter z `klienci/polecenia.py`.

Adapter jest wskazany NAZWĄ i rozwiązywany przy wykonaniu, a nie
importowany wprost: brak adaptera kończy wtedy jedno zadanie stanem
`blad` z czytelnym opisem, zamiast wywracać start całego workera.
Zupełność mapy (każdy rodzaj z `uslugi.kolejka.RODZAJE` i każdy adapter
sieciowy) pilnuje `tests/test_kolejka_zupelnosc.py`.
"""

from __future__ import annotations

from typing import Any, Callable, cast

from eliczydlo.bledy import KolejkaError
from eliczydlo.klienci import polecenia

#: rodzaj -> nazwa funkcji w `eliczydlo.klienci.polecenia`.
ADAPTERY: dict[str, str] = {
    "ksef_pull": "wykonaj_ksef_pull",
    "ksef_zbiorcze": "wykonaj_ksef_zbiorcze",
    "ksef_dosylka": "wykonaj_ksef_dosylke",
    "ksef_ponow_wysylke": "ponow_wysylke_zapisanej",
    "ksef_zamknij_szkic": "zamknij_szkic_nie_do_ponowienia",
    "ksef_identyfikator_zbiorczy": "wykonaj_ksef_identyfikator_zbiorczy",
    "faktura_wystaw": "wystaw_fakture_z_formularza",
    "faktura_wystaw_z_planu": "wystaw_fakture_z_planu",
    "faktura_wznow_planu": "wznow_plan_faktury",
    "faktura_zaliczkowa": "wystaw_zaliczke_z_formularza",
    "faktura_korekta": "koryguj_fakture_z_formularza",
    "ksef_rozstrzygnij_probe": "rozstrzygnij_probe_ksef",
    "jpk_wyslij_v7m": "wyslij_jpk_v7m",
    "ksef_wniosek_certyfikat": "wniosek_certyfikat_ksef",
    "jpk_wyslij_v7k": "wyslij_jpk_v7k",
    "jpk_dopytaj_status": "dopytaj_status_jpk",
    "kontrahent_sprawdz": "sprawdz_kontrahenta",
    "kontrahent_gus_sprawdz": "sprawdz_kontrahenta_gus",
    "kontrahent_vies_sprawdz": "sprawdz_vies_kontrahenta",
    "rachunek_dostawcy_sprawdz": "sprawdz_rachunek_dostawcy",
    "kurs_nbp_pobierz": "pobierz_kurs_nbp",
    "wycena_zobowiazan_walutowych": "wycen_zobowiazania_walutowe",
    "faktura_kurs_uzupelnij": "uzupelnij_kurs_zakupu",
    "faktura_sprzedazy_kurs_uzupelnij": "uzupelnij_kurs_sprzedazy",
    "faktura_zakup_zadekretuj": "zadekretuj_fakture_zakupu_z_formularza",
    "maly_podatnik_kurs": "potwierdz_kurs_malego_podatnika",
    "cit_stawka_potwierdz": "potwierdz_stawke_cit",
    "cit_kurs_art38ae": "zapisz_kurs_roku_art38ae_cit",
    "backup_wyslij": "wyslij_kopie_do_celow",
    "backup_pliki": "wyslij_pliki_do_celow",
    "edeklaracje_wyslij_test": "wyslij_zeznanie_testowo_edeklaracje",
    "edeklaracje_wyslij_test_z_konfiguracji": "wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji",
    "edeklaracje_status_test": "sprawdz_status_zeznania_testowo_edeklaracje",
    "faktura_email": "wyslij_fakture_email",
    "podsumowanie_email": "wyslij_podsumowanie_email",
    "aktualizacja_sprawdz": "sprawdz_aktualizacje_programu",
    "srodek_przyjmij": "przyjmij_srodek_trwaly",
    "bank_rozstrzygnij": "zatwierdz_dopasowanie",
    "bank_roznica_uzupelnij": "uzupelnij_roznice_kursowa",
}


def adapter(rodzaj: str) -> Callable[..., Any]:
    nazwa = ADAPTERY.get(rodzaj)
    if nazwa is None:
        raise KolejkaError(f"Rodzaj zadania {rodzaj!r} nie ma adaptera w mapie workera.", kod="kolejka.brak_adaptera")
    funkcja = getattr(polecenia, nazwa, None)
    if not callable(funkcja):
        raise KolejkaError(
            f"Adapter {nazwa!r} (rodzaj {rodzaj!r}) nie istnieje w klienci/polecenia.py.", kod="kolejka.brak_adaptera"
        )
    # `getattr` zwraca `Any`, a `callable` go nie zawęża; `cast` nazywa
    # to, co sprawdzenie wyżej już udowodniło (obiekt jest wywoływalny).
    return cast(Callable[..., Any], funkcja)
