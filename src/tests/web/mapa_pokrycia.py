"""Mapa: funkcja mutująca adaptera → ekran i etap, w którym trafia
na stronę.

Zbiór funkcji liczy MECHANICZNIE `test_web_pokrycie.py` (a nie ta lista):
każda publiczna funkcja `klienci/polecenia.py`, która woła funkcję
domenową otwierającą `transakcja`/`operacja`, piszącą plik
(`write_text`/`write_bytes`/`open("w")`) albo sama pisze plik. Ta mapa
jest deklaracją „która funkcja należy do którego ekranu i etapu" — test
żąda, by była KOMPLETNA (nowa funkcja mutująca adaptera bez wpisu czerwieni
bramkę) i by nie wskazywała funkcji, których adapter nie ma.

Test HTTP funkcji oznacza się dekoratorem `@pokrywa_mutacje("nazwa", …)`
(ten plik) na funkcji testowej w `tests/web/test_*.py`; test ma po POST
sprawdzić SKUTEK (wiersz w bazie, wpis `dziennik_zdarzen`, bajt w
`dane/eksport/`, wiersz `kolejka_zadan` dla operacji sieciowej), nie sam
kod 200 — harness sprawdza, że ciało testu w ogóle zagląda do jednego z
tych miejsc.

Autor ekranu dopisuje swoje funkcje tylko, gdy ekran okaże się inny niż tu
zapisano (zmiana jednej linii); testy wołające funkcje dodaje do własnych
plików `tests/web/test_web_<ekran>.py`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple, TypeVar

_F = TypeVar("_F", bound=Callable[..., Any])


def pokrywa_mutacje(*funkcje: str) -> Callable[[_F], _F]:
    """Znacznik testu HTTP funkcji mutujących adaptera (czytany przez AST
    w `test_web_pokrycie.py`; w czasie działania nic nie robi)."""

    def dekorator(test: _F) -> _F:
        return test

    return dekorator


class Wpis(NamedTuple):
    ekran: str  # klucz z `web/ekrany_gui.py`
    etap: str  # etap, w którym funkcja trafia na stronę


MAPA: dict[str, Wpis] = {
    # --- etap ---
    "eksportuj_ksiege": Wpis("ksiega", "1e"),
    # Ręczny przychód bez faktury: okno, strona i CLI wołają tę samą usługę.
    "zaksieguj_przychod": Wpis("ksiega", "1e"),
    "drukuj_ksiege": Wpis("ksiega", "1e"),
    "eksportuj_zamkniecia": Wpis("zamkniecia", "4"),
    "eksportuj_srodki_trwale": Wpis("srodki_trwale", "4"),
    "eksportuj_rejestr_vat": Wpis("vat_jpk", "4"),
    "eksportuj_wyciagi": Wpis("bank", "3"),
    "ustaw_wynagrodzenie_natura": Wpis("ksiega", "1e"),
    "korekta_vat_po_utracie": Wpis("ksiega", "1e"),
    # Pulpit: „Sprawdź integralność bazy” (docelowo także Centrum → Backup).
    "sprawdz_integralnosc_bazy": Wpis("pulpit", "1e"),
    # --- etap: KSeF i faktury ---
    "dokoncz_ksiegowanie": Wpis("faktury_sprzedaz", "2"),
    # Kurs KPiR faktury sprzedaży bez kursu: strona zleca przez kolejkę (`faktura_sprzedazy_kurs_uzupelnij`).
    "uzupelnij_kurs_sprzedazy": Wpis("faktury_sprzedaz", "2"),
    "wystaw_fakture": Wpis("faktury_sprzedaz", "2"),
    # Odpowiednik z napisami formularza (rodzaj kolejki `faktura_wystaw`): woła `wystaw_fakture`.
    "wystaw_fakture_z_formularza": Wpis("faktury_sprzedaz", "2"),
    # ZAL i ROZ: jedna droga dla okna, strony i CLI; odmowa dla spółki przed numeracją.
    "wystaw_zaliczke_lub_rozliczenie": Wpis("faktury_zaliczkowe", "2"),
    "zaksieguj_wykonanie_zaliczki": Wpis("faktury_zaliczkowe", "2"),
    # Napisy formularza (rodzaj kolejki `faktura_zaliczkowa`): woła `wystaw_zaliczke_lub_rozliczenie`.
    "wystaw_zaliczke_z_formularza": Wpis("faktury_zaliczkowe", "2"),
    # Korekta FV, ZAL i ROZ: jedna droga dla okna, strony i CLI; tor (KPiR albo spółka) wybiera adapter.
    "koryguj_fakture": Wpis("faktury_korekty", "2"),
    # Napisy formularza (rodzaj kolejki `faktura_korekta`): woła `koryguj_fakture`.
    "koryguj_fakture_z_formularza": Wpis("faktury_korekty", "2"),
    "zadekretuj_fakture_sprzedazy": Wpis("faktury_sprzedaz", "2"),
    "rozstrzygnij_probe_ksef": Wpis("faktury_sprzedaz", "2"),
    "rozstrzygnij_probe_ksef_recznie": Wpis("faktury_sprzedaz", "2"),
    "odrzuc_numer_zajety": Wpis("faktury_sprzedaz", "2"),
    # Dosłanie faktur offline: strona zleca przez kolejkę (rodzaj `ksef_dosylka`), CLI woła tę samą funkcję.
    "wykonaj_ksef_dosylke": Wpis("faktury_sprzedaz", "2"),
    # Ponowienie wysyłki szkicu z zamkniętą próbą: okno, strona i CLI wołają tę samą funkcję (rodzaj `ksef_ponow_wysylke`).
    "ponow_wysylke_zapisanej": Wpis("faktury_sprzedaz", "2"),
    # Zamknięcie szkicu po próbie: okno, strona i CLI wołają tę samą usługę (strona przez kolejkę, rodzaj `ksef_zamknij_szkic`).
    "zamknij_szkic_nie_do_ponowienia": Wpis("faktury_sprzedaz", "2"),
    # Identyfikator zbiorczy KSeF dla faktur zakupu z listy „Do zapłaty”: okno, strona i CLI wołają tę samą usługę.
    "wykonaj_ksef_identyfikator_zbiorczy": Wpis("kontrahenci", "2"),
    # Przypadek trybu offline i data zakończenia przyczyny: okno, strona i CLI wołają tę samą funkcję.
    "zadeklaruj_przypadek_offline": Wpis("faktury_sprzedaz", "2"),
    "ustaw_srodowisko_offline": Wpis("faktury_sprzedaz", "2"),
    # Rodzaj towar/usługa pozycji z załącznika nr 15 na wystawionej fakturze: okno, strona i CLI wołają tę samą usługę.
    "ustaw_rodzaj_zal15_faktury": Wpis("faktury_sprzedaz", "2"),
    "potwierdz_monitoring": Wpis("skrzynka", "2"),
    "potwierdz_pkd": Wpis("skrzynka", "2"),
    "zapisz_zdarzenie_podmiotu": Wpis("skrzynka", "2"),
    "wycofaj_zdarzenie": Wpis("skrzynka", "2"),
    # Decyzje organu o ratach (ekran Skrzynka, przycisk „Decyzje organu”): okno i strona wołają te same funkcje co CLI `podatki decyzja`.
    "dodaj_decyzje_organu": Wpis("skrzynka", "2"),
    "dodaj_wniosek_rachunek_vat": Wpis("skrzynka", "2"),
    "zapisz_postanowienie_rachunek_vat": Wpis("skrzynka", "2"),
    "dodaj_obnizenie_zobowiazania_vat": Wpis("skrzynka", "2"),
    "usun_obnizenie_zobowiazania_vat": Wpis("skrzynka", "2b"),
    "usun_decyzje_organu": Wpis("skrzynka", "2"),
    "zaplac_rate_decyzji": Wpis("skrzynka", "2"),
    "otworz_likwidacje": Wpis("skrzynka", "2"),
    "wpisz_ogloszenie_likwidacji": Wpis("skrzynka", "2"),
    "wystaw_fakture_z_planu": Wpis("faktury_sprzedaz", "2"),
    "porzuc_plan": Wpis("faktury_sprzedaz", "2"),
    "wznow_plan_faktury": Wpis("faktury_sprzedaz", "2"),
    "zaplanuj_podobna": Wpis("faktury_sprzedaz", "2"),
    "przygotuj_plany_cykliczne": Wpis("faktury_sprzedaz", "2"),
    # Zatrzymanie i wznowienie szablonu cyklicznego: strona planów i CLI wołają tę samą usługę.
    "zatrzymaj_szablon_cykliczny": Wpis("faktury_sprzedaz", "2"),
    "wznow_szablon_cykliczny": Wpis("faktury_sprzedaz", "2"),
    # Zdjęcie wskazania zastępowanej faktury ze szkicu: kreator na stronie, okno i `faktury odepnij-zastepowana`.
    "odepnij_zastepowana_od_szkicu": Wpis("faktury_sprzedaz", "2"),
    "dodaj_szablon_cykliczny": Wpis("faktury_sprzedaz", "2"),
    "ustaw_znaczniki_szablonu_cyklicznego": Wpis("faktury_sprzedaz", "2"),
    # Kartoteka pozycji na stronie planów: dodanie, zmiana ceny, aktywacja (ta sama usługa co CLI `pozycje`).
    "dodaj_pozycje_kartoteki": Wpis("faktury_sprzedaz", "2"),
    "ustaw_cene_pozycji_kartoteki": Wpis("faktury_sprzedaz", "2"),
    "zmien_stan_pozycji_kartoteki": Wpis("faktury_sprzedaz", "2"),
    # Ewidencja wyposażenia na stronie środków trwałych (ta sama usługa co CLI `wyposazenie dodaj`).
    "dodaj_wyposazenie": Wpis("srodki_trwale", "2"),
    "zlikwiduj_wyposazenie": Wpis("srodki_trwale", "2"),
    "wykonaj_ksef_pull": Wpis("faktury_zakup", "2"),
    "wykonaj_ksef_zbiorcze": Wpis("faktury_zakup", "2"),
    "zaksieguj_fakture_zakupu": Wpis("faktury_zakup", "2"),
    "dodaj_zakup_zagraniczny": Wpis("faktury_zakup", "2"),
    "uzupelnij_adres_dostawcy_zakupu": Wpis("faktury_zakup", "2"),
    "ustaw_odliczenie_zakupu_zagranicznego": Wpis("faktury_zakup", "2"),
    "zapisz_dokument_wewnetrzny": Wpis("faktury_zakup", "2"),
    "anuluj_dokument_wewnetrzny": Wpis("faktury_zakup", "2"),
    "zapisz_przemieszczenie": Wpis("faktury_zakup", "2"),
    "zapisz_call_off": Wpis("faktury_zakup", "2"),
    "przejecie_call_off": Wpis("faktury_zakup", "2"),
    "rozlicz_call_off": Wpis("faktury_zakup", "2"),
    "powrot_call_off": Wpis("faktury_zakup", "2"),
    "ustanie_call_off": Wpis("faktury_zakup", "2"),
    "zamknij_wylaczenie": Wpis("faktury_zakup", "2"),
    "ustanie_wylaczenia": Wpis("faktury_zakup", "2"),
    "anuluj_przemieszczenie": Wpis("faktury_zakup", "2"),
    "zapisz_dowod_przemieszczenia": Wpis("faktury_zakup", "2"),
    "zapisz_stawke_przemieszczenia": Wpis("faktury_zakup", "2"),
    "anuluj_call_off": Wpis("faktury_zakup", "2"),
    "anuluj_zdarzenie_call_off": Wpis("faktury_zakup", "2"),
    "wycofaj_zakup_poza_ksef": Wpis("faktury_zakup", "2"),
    "zapisz_raport_kasy": Wpis("faktury_sprzedaz", "2"),
    # Usunięcie błędnego raportu kasy (RO): okno, strona i CLI wołają tę samą funkcję.
    "usun_raport_kasy": Wpis("faktury_sprzedaz", "2"),
    # Storno błędnego raportu kasy (RO), także z zamkniętego miesiąca: okno, strona i CLI wołają tę samą funkcję.
    "storno_raportu_kasy": Wpis("faktury_sprzedaz", "2"),
    # Zapłata spoza wyciągu za fakturę sprzedaży na metodzie kasowej: okno, strona i CLI wołają tę samą funkcję.
    "zaplac_fakture_kasowo": Wpis("faktury_sprzedaz", "2"),
    # Ta sama zapłata po stronie zakupu (art. 86 ust. 10e): okno, strona i CLI wołają tę samą funkcję.
    "zaplac_zakup_kasowo": Wpis("faktury_zakup", "2"),
    "podziel_korekte_zakupu_kasowo": Wpis("faktury_zakup", "2"),
    # Cofnięcie błędnej zapłaty kasowej (sprzedaż i zakup): lista na ekranie sprzedaży w oknie i na stronie, CLI `cofnij`.
    "cofnij_zaplate_kasowa": Wpis("faktury_sprzedaz", "2"),
    "pobierz_kurs_nbp": Wpis("faktury_zakup", "2"),
    "uzupelnij_kurs_zakupu": Wpis("faktury_zakup", "2"),
    "zapisz_kurs_oryginalu_korekty": Wpis("faktury_zakup", "2"),
    # Faktury VAT RR (art. 116 ustawy o VAT): rolnik, wystawienie i zapłata na ekranie zakupów.
    "dodaj_rolnika_rr": Wpis("faktury_zakup", "2"),
    "zmien_rolnika_rr": Wpis("faktury_zakup", "2"),
    "wystaw_fakture_rr": Wpis("faktury_zakup", "2"),
    "zaplac_fakture_rr": Wpis("faktury_zakup", "2"),
    "cofnij_zaplate_rr": Wpis("faktury_zakup", "2"),
    "skoryguj_fakture_rr": Wpis("faktury_zakup", "2"),
    "rozlicz_korekte_rr": Wpis("faktury_zakup", "2"),
    "wystaw_wezwanie_do_zaplaty": Wpis("faktury_sprzedaz", "2"),
    "pomin_fakture_zakupu": Wpis("faktury_zakup", "2"),
    "oznacz_zakup_jako_reprezentacje": Wpis("faktury_zakup", "2"),
    "cofnij_pominiecie_faktury_zakupu": Wpis("faktury_zakup", "2"),
    # Reguły księgowania zakupu według NIP sprzedawcy (migracja 0061):
    # ekran faktur zakupu, sekcja "Reguły zakupu" pod tor KPiR.
    "dodaj_regule_zakupu": Wpis("faktury_zakup", "2"),
    "usun_regule_zakupu": Wpis("faktury_zakup", "2"),
    "ustaw_zwiazek_zakupu": Wpis("vat_jpk", "4"),
    "cofnij_zwiazek_zakupu": Wpis("vat_jpk", "4"),
    "odrzuc_propozycje_reguly": Wpis("faktury_zakup", "2"),
    # Wydruk PDF faktury VAT RR: okno (Faktury zakupu) i strona wołają tę samą usługę co CLI `rr pdf`.
    "pdf_faktury_rr": Wpis("faktury_zakup", "2"),
    "wyslij_fakture_email": Wpis("faktury_sprzedaz", "2"),
    "zbuduj_teke_ksiegowa": Wpis("dokumenty", "2"),
    "zadekretuj_fakture_zakupu": Wpis("faktury_zakup", "2"),
    # Napisy formularza (rodzaj kolejki `faktura_zakup_zadekretuj`): woła `zadekretuj_fakture_zakupu`.
    "zadekretuj_fakture_zakupu_z_formularza": Wpis("faktury_zakup", "2"),
    "sprawdz_kontrahenta": Wpis("kontrahenci", "2"),
    "sprawdz_kontrahenta_gus": Wpis("kontrahenci", "2"),
    "sprawdz_vies_kontrahenta": Wpis("kontrahenci", "2"),
    "sprawdz_rachunek_dostawcy": Wpis("kontrahenci", "2"),
    # Ręczna karta kontrahenta: okno, strona i `kontrahenci dodaj` wołają tę samą funkcję.
    "zapisz_kontrahenta": Wpis("kontrahenci", "2"),
    # ZAW-NR i zapłata gotówką z listy „Do zapłaty” (okno i strona, ta sama usługa co `kontrahenci zaw-nr` i `zaplata-bez-rachunku`).
    "zapisz_zawiadomienie_zaw_nr": Wpis("kontrahenci", "2"),
    "usun_zawiadomienie_zaw_nr": Wpis("kontrahenci", "2"),
    "zapisz_zaplate_bez_rachunku": Wpis("kontrahenci", "2"),
    # Cofnięcie ostatniej zapłaty gotówką (z powodem w dzienniku): okno, strona i CLI wołają tę samą usługę.
    "cofnij_zaplate_bez_rachunku": Wpis("kontrahenci", "2"),
    "oznacz_dokument_duplikatem": Wpis("dokumenty", "2"),
    "oznacz_dokumenty_rozne": Wpis("dokumenty", "2"),
    "ustaw_date_dokumentu": Wpis("dokumenty", "2"),
    "powiaz_dokument_z_encja": Wpis("dokumenty", "2"),
    "odwiaz_dokument_z_encja": Wpis("dokumenty", "2"),
    # Rejestr umów i polis na stronie Dokumenty: skan bajtami, zamknięcie po numerze (ta sama usługa co CLI `umowy`).
    "dodaj_umowe": Wpis("dokumenty", "2"),
    "dodaj_umowe_z_bajtow": Wpis("dokumenty", "2"),
    "zamknij_umowe": Wpis("dokumenty", "2"),
    # --- etap: rozliczenie miesiąca i podatki miesięczne ---
    "zapisz_wplate": Wpis("podatki", "3"),
    "usun_wplate": Wpis("podatki", "3"),
    "ustal_okres_wplaty_cit": Wpis("podatki", "3"),
    "zapisz_wydruk_zaliczki": Wpis("podatki", "3"),
    "przeklasyfikuj_zaliczke_na_ryczalt": Wpis("podatki", "3"),
    "zapisz_wydruk_pit36l": Wpis("podatki", "3"),
    "zapisz_zwrot_nadplaty": Wpis("podatki", "3"),
    "usun_zwrot_nadplaty": Wpis("podatki", "3"),
    "zapisz_wydruk_pit36": Wpis("podatki", "3"),
    # Obroty i salda: okno i strona wołają tę samą funkcję co `ksiegi obroty --csv` i `ksiegi ksiega --csv`.
    "zapisz_zestawienie_obrotow_csv": Wpis("ksiegi_obroty_salda", "5"),
    "zapisz_ksiege_glowna_csv": Wpis("ksiegi_obroty_salda", "5"),
    # Zamknięcie próby JPK (przyjętej albo odrzuconej): okno i strona wołają tę samą funkcję co `jpk zamknij-probe`.
    "zamknij_probe_jpk": Wpis("vat_jpk", "4"),
    # Dopytanie o status przerwanej wysyłki JPK: okno i strona wołają tę samą funkcję co `jpk dopytaj-status`.
    "dopytaj_status_jpk": Wpis("vat_jpk", "4"),
    # Nadwyżka z poprzedniej deklaracji (P_39) wpisana przez człowieka: okno i strona wołają tę samą funkcję co `jpk nadwyzka-otwarcia`.
    "ustaw_nadwyzke_otwarcia_jpk": Wpis("vat_jpk", "4"),
    # Zestawienie roczne CIT: okno i strona wołają tę samą funkcję co `cit roczne --wydruk`.
    "zapisz_wydruk_ewidencji_rocznej_cit": Wpis("cit", "4"),
    "zapisz_wydruk_skladki": Wpis("podatki", "3"),
    # --- plik PNG z kodem QR przelewu (standard ZBP 2D), ekran kroku 6 ---
    "zapisz_kod_qr_przelewu": Wpis("platnosci_miesiaca", "3"),
    # --- podsumowanie miesiąca: plik PDF i jego wysyłka mailem ---
    "zapisz_podsumowanie_pdf": Wpis("podsumowanie_miesiaca", "3"),
    # Wysyłka na stronie idzie rodzajem kolejki `podsumowanie_email`; adapter
    # jest na liście ZAPISY przez `dokladane_na_serwerze=("klient",)`.
    "wyslij_podsumowanie_email": Wpis("podsumowanie_miesiaca", "3"),
    # --- plik XML zeznania PIT-36L ---
    "zapisz_xml_pit36l": Wpis("podatki", "3"),
    # --- plik XML zeznania PIT-36 (skala) i dane zeznania: adres i małżonek ---
    "zapisz_xml_pit36": Wpis("podatki", "3"),
    "zapisz_dane_pit36": Wpis("podatki", "3"),
    "dodaj_ulge_pit36": Wpis("podatki", "3"),
    "usun_ulge_pit36": Wpis("podatki", "3"),
    # --- plik DRA w KEDU 5.7 i odnotowanie jego złożenia ---
    "zapisz_dra_kedu": Wpis("podatki", "3"),
    # Przycisk „Pokaż DRA”: ten sam ekran i etap co zapis, bez pliku na dysku.
    # Zgłoszenia ZUS (ZUA, ZZA, ZWUA) w kartotece „Osoby i umowy”, dla każdej formy; okno i strona wołają tę samą usługę.
    "zapisz_zgloszenie_zus": Wpis("kartoteka_placowa", "5"),
    "odnotuj_zlozenie_dra_kedu": Wpis("podatki", "3"),
    "oznacz_kontrole_zakonczona": Wpis("kontrola_miesiaca", "3"),
    "dopasuj_wyciag_i_eksportuj": Wpis("bank", "3"),
    "importuj_mt940_wyciagu": Wpis("bank", "3"),
    "importuj_mt940_z_bajtow": Wpis("bank", "3"),
    # CSV z dysku (wiersz poleceń i okno) i z bajtów (strona, okno zdalne): ta sama usługa.
    "importuj_csv_wyciagu": Wpis("bank", "3"),
    "importuj_csv_wyciagu_z_bajtow": Wpis("bank", "3"),
    "zatwierdz_dopasowanie": Wpis("bank", "3"),
    # Rozdział wpłaty na kilka faktur i cofnięcie przypisania: okno, strona i CLI wołają te same usługi.
    "rozdziel_wplate": Wpis("bank", "3"),
    "cofnij_przypisanie": Wpis("bank", "3"),
    # Poprawka kwoty w walucie faktury wiersza różnicy kursowej: okno, strona i CLI wołają tę samą usługę.
    "popraw_kwote_roznicy": Wpis("bank", "3"),
    "oznacz_bez_dopasowania": Wpis("bank", "3"),
    "rozdziel_zaplate_zakupu": Wpis("bank", "3"),
    "cofnij_rozdzial_zakupu": Wpis("bank", "3"),
    "cofnij_brak_dopasowania": Wpis("bank", "3"),
    "ustaw_date_zlecenia": Wpis("bank", "3"),
    # Znacznik MPP i uzupełnienie różnicy kursowej: okno, strona i CLI wołają te same usługi.
    "ustaw_znacznik_mpp": Wpis("bank", "3"),
    "uzupelnij_roznice_kursowa": Wpis("bank", "3"),
    "domknij_rozrachunki_z_wyciagu": Wpis("bank", "3"),
    "rozlicz_rozrachunek": Wpis("bank", "3"),
    "cofnij_rozliczenie": Wpis("bank", "3"),
    "ksieguj_ruch_zaliczki_z_wyciagu": Wpis("bank", "3"),
    "zatwierdz_propozycje_bankowa": Wpis("bank", "3"),
    "odrzuc_propozycje_bankowa": Wpis("bank", "3"),
    "cofnij_decyzje_propozycji_bankowa": Wpis("bank", "3"),
    "rozstrzygnij_rozjazd_salda_bankowy": Wpis("bank", "3"),
    "dodaj_regule_bankowa": Wpis("bank", "3"),
    "usun_regule_bankowa": Wpis("bank", "3"),
    "odnotuj_zlozenie": Wpis("wysylki_miesiaca", "3"),
    "zmien_status_zlozenia": Wpis("wysylki_miesiaca", "3"),
    "domknij_miesiac": Wpis("zamkniecie_krok7", "3"),
    # --- etap: zamknięcia, rok, środki trwałe, VAT/JPK ---
    "zamknij_miesiac": Wpis("zamkniecia", "4"),
    "zamknij_rok": Wpis("zamkniecia", "4"),
    # Okres obrotowy spółki (księgi handlowe): ta sama funkcja co `ksiegi okres otworz`, `ksiegi zamknij`, `ksiegi wynik-rozlicz`.
    "otworz_okres_obrotowy": Wpis("zamkniecia", "4"),
    "zamknij_okres": Wpis("zamkniecia", "4"),
    "popraw_okres_obrotowy": Wpis("zamkniecia", "4"),
    "usun_okres_obrotowy": Wpis("zamkniecia", "4"),
    "rozlicz_wynik_finansowy": Wpis("zamkniecia", "4"),
    "wycen_zobowiazania_walutowe": Wpis("zamkniecia", "4"),
    "cofnij_wycene_zobowiazania": Wpis("zamkniecia", "4"),
    "zapisz_remanent_poczatkowy": Wpis("remanenty", "4"),
    "zapisz_remanent_koncowy": Wpis("remanenty", "4"),
    "zapisz_remanent_miesieczny": Wpis("remanenty", "4"),
    "wycofaj_remanent_miesieczny": Wpis("remanenty", "4"),
    "zapisz_zakonczenie_dzialalnosci": Wpis("remanenty", "4"),
    "zapisz_spis_zakonczenia": Wpis("remanenty", "4"),
    "zapisz_przeksztalcenia": Wpis("remanenty", "4"),
    "zapisz_spis_przeksztalcenia": Wpis("remanenty", "4"),
    "korekta_przeksztalcenia": Wpis("remanenty", "4"),
    "eksportuj_remanenty": Wpis("remanenty", "4"),
    "zarejestruj_zalacznik_roczny": Wpis("rozliczenie_roczne", "4"),
    # Wersja dla strony (bajty z przeglądarki zamiast ścieżki z QFileDialog).
    "zarejestruj_zalacznik_roczny_z_bajtow": Wpis("rozliczenie_roczne", "4"),
    # Straty z lat ubiegłych (art. 9 ust. 3) — sekcja na ekranie „Rozliczenie roczne”.
    "dodaj_strate": Wpis("rozliczenie_roczne", "4"),
    "wylicz_strate_z_ksiag": Wpis("rozliczenie_roczne", "4"),
    "odlicz_strate": Wpis("rozliczenie_roczne", "4"),
    "usun_odliczenie_straty": Wpis("rozliczenie_roczne", "4"),
    "usun_strate": Wpis("rozliczenie_roczne", "4"),
    "przyjmij_srodek_trwaly": Wpis("srodki_trwale", "4"),
    "oznacz_zakup_jako_nie_srodek": Wpis("srodki_trwale", "4"),
    "zaksieguj_odpis": Wpis("srodki_trwale", "4"),
    "stornuj_odpis": Wpis("srodki_trwale", "4"),
    "zbadz_skladnik": Wpis("srodki_trwale", "4"),
    "zmien_stawke_roku": Wpis("srodki_trwale", "4"),
    "uzupelnij_dane_jpk_st": Wpis("srodki_trwale", "4"),
    "generuj_jpk_v7k": Wpis("vat_jpk", "4"),
    "generuj_jpk_v7m": Wpis("vat_jpk", "4"),
    "generuj_jpk_pkpir": Wpis("vat_jpk", "4"),
    "generuj_jpk_st": Wpis("vat_jpk", "4"),
    "wyslij_jpk_v7k": Wpis("vat_jpk", "4"),
    "wyslij_jpk_v7m": Wpis("vat_jpk", "4"),
    "ustal_kartoteke_vat_spolki": Wpis("vat_jpk", "4"),
    "popraw_kartoteke_vat_spolki": Wpis("vat_jpk", "4"),
    "wpisz_pojazd_vat": Wpis("vat_jpk", "4"),
    "uzupelnij_zrodlo_proporcji_vat": Wpis("vat_jpk", "4"),
    "uzupelnij_mk_zakupu_vat": Wpis("vat_jpk", "4"),
    "zapisz_dane_srodka_vat": Wpis("vat_jpk", "4"),
    "zapisz_dane_srodka_nabycia_vat": Wpis("vat_jpk", "4"),
    "zmiana_przeznaczenia_vat": Wpis("vat_jpk", "4"),
    "popraw_oddanie_korekty_vat": Wpis("vat_jpk", "4"),
    "zastosuj_ulge_zle_dlugi_vat": Wpis("vat_jpk", "4"),
    "generuj_jpk_kr_pd": Wpis("jpk_kr_pd", "4"),
    "potwierdz_zera_jpk_kr_pd": Wpis("jpk_kr_pd", "4"),
    "potwierdz_zakres_jpk_kr_pd": Wpis("jpk_kr_pd", "4"),
    "zapisz_vat_ue": Wpis("vat_ue", "4"),
    # Procedura OSS (VIU-DO): okno, strona i CLI `oss` wołają te same funkcje; ekran „OSS” w etapie 4.
    "zarejestruj_oss": Wpis("oss", "4"),
    "korekta_rejestracji_oss": Wpis("oss", "4"),
    "przelicz_wiersze_oss": Wpis("oss", "4"),
    "ustaw_kurs_ebc_oss": Wpis("oss", "4"),
    "zapisz_kwote_spoza_faktur_oss": Wpis("oss", "4"),
    "usun_kwote_spoza_faktur_oss": Wpis("oss", "4"),
    "zloz_viu_do": Wpis("oss", "4"),
    "zarejestruj_ioss": Wpis("oss", "4"),
    "zloz_ioss": Wpis("oss", "4"),
    "zapisz_zestawienie_ioss": Wpis("oss", "4"),
    "usun_zestawienie_ioss": Wpis("oss", "4"),
    "potwierdz_brak_sprzedazy_ioss": Wpis("oss", "4"),
    "cofnij_brak_sprzedazy_ioss": Wpis("oss", "4"),
    "odnotuj_zlozenie_vat_ue": Wpis("vat_ue", "4"),
    "odnotuj_korekte_call_off_vat_ue": Wpis("vat_ue", "4"),
    "zapisz_wnt_ue": Wpis("vat_ue", "4"),
    "zapisz_import_ue": Wpis("vat_ue", "4"),
    "ustaw_odliczenie_nabycia_ue": Wpis("vat_ue", "4"),
    "usun_nabycie_ue": Wpis("vat_ue", "4"),
    "wycofaj_nabycie_ue": Wpis("vat_ue", "4"),
    "wycofaj_dowod_ue": Wpis("vat_ue", "4"),
    "zapisz_dowod_wdt_ue": Wpis("vat_ue", "4"),
    "zapisz_korekte_nabycia_ue": Wpis("vat_ue", "4"),
    "zapisz_stawke_krajowa_ue": Wpis("vat_ue", "4"),
    # --- etap 4: PIT-11 i danina (informacje od płatnika, wydruk daniny) ---
    "zapisz_informacje_pit11": Wpis("pit11_danina", "4"),
    "usun_informacje_pit11": Wpis("pit11_danina", "4"),
    "zapisz_wydruk_danina_solidarnosciowa": Wpis("pit11_danina", "4"),
    # --- etap w3: bramka TESTOWA e-Deklaracji ---
    # Wysyłka ze strony idzie rodzajem `edeklaracje_wyslij_test_z_konfiguracji`: kwotę
    # autoryzującą czyta worker z config.toml [jpk], nie przechodzi przez żądanie ani kolejkę.
    "wyslij_zeznanie_testowo_edeklaracje": Wpis("podatki", "w3"),
    "wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji": Wpis("podatki", "w3"),
    "sprawdz_status_zeznania_testowo_edeklaracje": Wpis("podatki", "w3"),
    "zapisz_plik_zeznania_z_bajtow": Wpis("podatki", "w3"),
    # --- etap: kartoteki, księgi handlowe, centrum ---
    "zapisz_profil_podatkowy": Wpis("profile_podatkowe", "5"),
    "potwierdz_kurs_malego_podatnika": Wpis("vat_jpk", "4"),
    "potwierdz_zerowa_sprzedaz_vat": Wpis("vat_jpk", "4"),
    "cofnij_zerowa_sprzedaz_vat": Wpis("vat_jpk", "4"),
    "zapisz_podstawe_zaliczek_uproszczonych": Wpis("profile_podatkowe", "5"),
    "zapisz_przychod_roku_malego_podatnika": Wpis("profile_podatkowe", "5"),
    "zaplanuj_zmiane_profilu_podatkowego": Wpis("profile_podatkowe", "5"),
    "popraw_profil_podatkowy": Wpis("profile_podatkowe", "5"),
    "ustaw_metode_kasowa_profilu": Wpis("profile_podatkowe", "5"),
    "zapisz_zawieszenie": Wpis("profile_podatkowe", "5"),
    "usun_zawieszenie": Wpis("profile_podatkowe", "5"),
    "wznow_zawieszenie": Wpis("profile_podatkowe", "5"),
    "ustaw_przychody_kasowe_zawieszenia": Wpis("profile_podatkowe", "5"),
    "zapisz_postepowanie_podatkowe": Wpis("postepowania_podatkowe", "5"),
    "zakoncz_postepowanie_podatkowe": Wpis("postepowania_podatkowe", "5"),
    "anuluj_zakonczenie_postepowania": Wpis("postepowania_podatkowe", "5"),
    "zapisz_doreczenie_postepowania": Wpis("postepowania_podatkowe", "5"),
    # Korespondencja z urzędem (Ordynacja): strona i okno wołają te same funkcje co CLI `ordynacja`.
    "zapisz_pelnomocnictwo": Wpis("korespondencja_urzedu", "5"),
    "odwolaj_pelnomocnictwo": Wpis("korespondencja_urzedu", "5"),
    "zapisz_interpretacje": Wpis("korespondencja_urzedu", "5"),
    "zapisz_doreczenie_interpretacji": Wpis("korespondencja_urzedu", "5"),
    "zapisz_zmiane_interpretacji": Wpis("korespondencja_urzedu", "5"),
    "zapisz_wydanie_interpretacji": Wpis("korespondencja_urzedu", "5"),
    "zmien_dni_wylaczone": Wpis("korespondencja_urzedu", "5"),
    "zamknij_wniosek": Wpis("korespondencja_urzedu", "5"),
    "dopisz_dowod_otrzymania": Wpis("korespondencja_urzedu", "5"),
    "uniewaznij_wpis": Wpis("korespondencja_urzedu", "5"),
    "zalatw_pismo": Wpis("korespondencja_urzedu", "5"),
    "zapisz_pismo_organu": Wpis("korespondencja_urzedu", "5"),
    "zapisz_odbior_pisma": Wpis("korespondencja_urzedu", "5"),
    "zapisz_mdr_schemat": Wpis("korespondencja_urzedu", "5"),
    "zapisz_mdr_otrzymano": Wpis("korespondencja_urzedu", "5"),
    "zapisz_mdr_stosowanie": Wpis("korespondencja_urzedu", "5"),
    "zapisz_przekazanie_mdr": Wpis("korespondencja_urzedu", "5"),
    "ustaw_podmiot_powiazany_kontrahenta": Wpis("profile_podatkowe", "5"),
    "zapisz_profil_ubezpieczonego": Wpis("profile_ubezpieczeniowe", "5"),
    "zapisz_okres_ubezpieczenia": Wpis("profile_ubezpieczeniowe", "5"),
    "zapisz_podstawe_etatu": Wpis("profile_ubezpieczeniowe", "5"),
    # Kartoteka płacowa (`/kartoteka-placowa/podstawa-etatu-zamknij`) woła tę samą funkcję; jej test HTTP też ma
    # `@pokrywa_mutacje`, a mapa trzyma jeden ekran na funkcję.
    "zamknij_podstawe_etatu": Wpis("profile_ubezpieczeniowe", "5"),
    "popraw_podstawe_etatu": Wpis("profile_ubezpieczeniowe", "5"),
    "usun_podstawe_etatu": Wpis("profile_ubezpieczeniowe", "5"),
    "zapisz_skladke_reczna": Wpis("profile_ubezpieczeniowe", "5"),
    "zamknij_okres_ubezpieczenia": Wpis("profile_ubezpieczeniowe", "5"),
    "usun_okres_ubezpieczenia": Wpis("profile_ubezpieczeniowe", "5"),
    "dezaktywuj_osobe_ubezpieczenia": Wpis("profile_ubezpieczeniowe", "5"),
    "przywroc_osobe_ubezpieczenia": Wpis("profile_ubezpieczeniowe", "5"),
    "popraw_osobe_ubezpieczenia": Wpis("profile_ubezpieczeniowe", "5"),
    "popraw_podstawe_okresu": Wpis("profile_ubezpieczeniowe", "5"),
    "zapisz_podstawe_mzp": Wpis("profile_ubezpieczeniowe", "5"),
    "zapisz_ulge_skladkowa": Wpis("profile_ubezpieczeniowe", "5"),
    "usun_ulge_skladkowa": Wpis("profile_ubezpieczeniowe", "5"),
    "zapisz_umowe_placowa": Wpis("kartoteka_placowa", "5"),
    "zakoncz_umowe_placowa": Wpis("kartoteka_placowa", "5"),
    "zapisz_stope_wypadkowa": Wpis("kartoteka_placowa", "5"),
    "zapisz_status_osoby": Wpis("kartoteka_placowa", "5"),
    "zapisz_dane_zgloszenia_osoby": Wpis("kartoteka_placowa", "5"),
    "zapisz_znacznik_niepelnosprawnosci": Wpis("kartoteka_placowa", "5"),
    "zamknij_znacznik_niepelnosprawnosci": Wpis("kartoteka_placowa", "5"),
    "usun_znacznik_niepelnosprawnosci": Wpis("kartoteka_placowa", "5"),
    "ustaw_zfss_dobrowolny": Wpis("kartoteka_placowa", "5"),
    "ustaw_zwolnienie_art21_umowy": Wpis("kartoteka_placowa", "5"),
    "ustaw_znacznik_fep": Wpis("kartoteka_placowa", "5"),
    "zakoncz_znacznik_fep": Wpis("kartoteka_placowa", "5"),
    "potwierdz_ciaglosc_zgloszenia_iwa": Wpis("kartoteka_placowa", "5"),
    "skoryguj_umowe_placowa": Wpis("kartoteka_placowa", "5"),
    "zakoncz_stope_wypadkowa": Wpis("kartoteka_placowa", "5"),
    "skoryguj_stope_wypadkowa": Wpis("kartoteka_placowa", "5"),
    # Lista płac (E5b): okno i strona, testy w `test_gui_lista_plac.py` i
    # `web/test_web_lista_plac.py`.
    "utworz_liste_plac": Wpis("lista_plac", "5b"),
    "dodaj_pozycje_listy_plac": Wpis("lista_plac", "5b"),
    # Usunięcie pozycji i roboczej listy: okno, strona i CLI (`place lista pozycja-usun`, `place lista usun`) wołają te same usługi.
    "usun_pozycje_listy_plac": Wpis("lista_plac", "5b"),
    # Wpis rodzaju umowy pozycji sprzed migracji 0343 (okno, strona i CLI `place lista pozycja-rodzaj` wołają tę usługę).
    "ustaw_rodzaj_pozycji_listy_plac": Wpis("lista_plac", "5b"),
    # Brutto z praw autorskich pozycji sprzed migracji 0343 (okno, strona i CLI `place lista pozycja-autorskie`).
    "ustaw_autorskie_pozycji_listy_plac": Wpis("lista_plac", "5b"),
    # Podstawa chorobowa pozycji sprzed migracji 0476 (okno, strona i CLI `place lista podstawa-chorobowa` wołają tę usługę).
    "ustaw_podstawe_chorobowej_pozycji": Wpis("lista_plac", "5b"),
    "usun_liste_plac": Wpis("lista_plac", "5b"),
    # Nieobecność 331 na roboczej liście (okno i strona, ta sama usługa co `place lista nieobecnosc`).
    "dodaj_nieobecnosc_listy_plac": Wpis("lista_plac", "5b"),
    "zapisz_ewidencje_czasu_pracy_listy": Wpis("lista_plac", "5b"),
    "zapisz_ekwiwalent_urlopu_listy": Wpis("lista_plac", "5b"),
    "zatwierdz_liste_plac": Wpis("lista_plac", "5b"),
    "ustaw_przekazanie_ppk_listy": Wpis("lista_plac", "5b"),
    "zaksieguj_liste_plac": Wpis("lista_plac", "5b"),
    # Przeliczenie roboczej listy (okno, strona i CLI `place lista przelicz`). Podgląd bierze blokadę pisarza, więc
    # okno wysyła go na serwer; zatwierdzenie zapisuje dokładnie ten podgląd, sprawdzony kodem.
    "przelicz_liste_plac": Wpis("lista_plac", "5b"),
    "zatwierdz_przeliczenie_listy_plac": Wpis("lista_plac", "5b"),
    # PIT-4R i PIT-11 płatnika (E5d): okno i strona, testy w `test_web_deklaracje_place.py`.
    # Odnotowanie ze strony idzie bajtami (`odnotuj_pit4r_z_bajtow`), a ta funkcja woła `odnotuj_pit4r`.
    "zapisz_pit4r": Wpis("deklaracje_place", "5d"),
    "odnotuj_pit4r": Wpis("deklaracje_place", "5d"),
    "odnotuj_pit4r_z_bajtow": Wpis("deklaracje_place", "5d"),
    "ustaw_adres_pit11": Wpis("deklaracje_place", "5d"),
    "wystaw_pit11": Wpis("deklaracje_place", "5d"),
    "zapisz_wniosek_pit11": Wpis("deklaracje_place", "5d"),
    # Dywidenda i odsetki od pożyczki wspólnika (KSH art. 193-195, PIT art. 30a): ten sam ekran płatnika.
    "cofnij_dywidende": Wpis("deklaracje_place", "5d"),
    "zapisz_dywidende": Wpis("deklaracje_place", "5d"),
    "zapisz_odsetki_wspolnika": Wpis("deklaracje_place", "5d"),
    "zapisz_rezydencje_odbiorcy": Wpis("deklaracje_place", "5d"),
    # Usunięcie błędnego wpisu wspólnika (ślad w dzienniku): ten sam ekran płatnika. Lista wpisów
    # (`wpisy_wspolnikow`) jest odczytem, więc nie należy do mapy mutacji.
    "usun_wpis_wspolnika": Wpis("deklaracje_place", "5d"),
    # Pożyczka między spółką a wspólnikiem (PCC art. 9 pkt 10 lit. i, art. 4 pkt 7): ten sam ekran płatnika.
    "zapisz_pozyczke_wspolnika": Wpis("deklaracje_place", "5d"),
    "usun_pozyczke_wspolnika": Wpis("deklaracje_place", "5d"),
    # PIT-8AR płatnika (E5d, ta sama strona co PIT-4R): testy w `test_web_deklaracje_pit8ar.py`.
    "wpisz_przychod_pit8ar": Wpis("deklaracje_place", "5d"),
    "zapisz_pit8ar": Wpis("deklaracje_place", "5d"),
    "usun_przychod_pit8ar": Wpis("deklaracje_place", "5d"),
    # Ekran „Płace > DRA i RCA płatnika” (E5c, etap 5c, tor obu ksiąg): plik KEDU z osobami,
    # odnotowanie, wpłata składek płatnika (E3c), nkup spółki. Testy w
    # `test_gui_dra_rca_platnika.py` i `web/test_web_dra_rca_platnika*.py`.
    "zapisz_dra_rca_kedu": Wpis("dra_rca_platnika", "5c"),
    "podglad_dra_rca_kedu": Wpis("dra_rca_platnika", "5c"),
    "odnotuj_zlozenie_dra_rca_kedu": Wpis("dra_rca_platnika", "5c"),
    # Potwierdzenie braku wypłat w miesiącu DRA: ten sam panel, co plik DRA płatnika.
    "potwierdz_brak_wyplat_zus": Wpis("dra_rca_platnika", "5c"),
    # Wynagrodzenie płatnika bez ujęcia w księgach oznaczone ręcznie: ten sam ekran co odnotowanie DRA.
    "oznacz_wynagrodzenie_ujete_recznie": Wpis("dra_rca_platnika", "5c"),
    # Lista nieobecności DRA: usunięcie wpisu z roboczej listy i zasiłku ZUS przed złożeniem DRA.
    "usun_nieobecnosc_listy_plac": Wpis("dra_rca_platnika", "5c"),
    "usun_nieobecnosc_zus_rsa": Wpis("dra_rca_platnika", "5c"),
    "zaplac_skladki_platnika": Wpis("dra_rca_platnika", "5c"),
    # Wpłata ze strony z potwierdzeniem idzie bajtami (`zaplac_skladki_platnika_z_bajtow`), a ta funkcja woła `zaplac_skladki_platnika`.
    "zaplac_skladki_platnika_z_bajtow": Wpis("dra_rca_platnika", "5c"),
    "ujmij_nkup_skladek_spolki": Wpis("dra_rca_platnika", "5c"),
    # Zasiłek ZUS (313) do ZUSRSA płatnika: panel DRA i RCA na stronie i w oknie, ta sama usługa co `place zasilek-zus dodaj`.
    "dodaj_nieobecnosc_zus_rsa": Wpis("dra_rca_platnika", "5c"),
    # Wniosek o wyrównanie do 100 % za miesiąc bez nowego zasiłku: ten sam ekran, ta sama usługa co CLI i okno.
    "zloz_wniosek_wyrownania_macierzynskiego": Wpis("dra_rca_platnika", "5c"),
    # Cofnięcie wniosku bez wpisu 311 z listy nieobecności DRA: ten sam ekran i ta sama usługa co `place zasilek-zus wniosek-wyrownania-usun`.
    "usun_wniosek_wyrownania": Wpis("dra_rca_platnika", "5c"),
    "dodaj_roznice_cit": Wpis("cit", "5c"),
    "ustal_profil_cit": Wpis("cit", "5c"),
    "usun_roznice_cit": Wpis("cit", "5c"),
    "uzupelnij_roznice_cit": Wpis("cit", "5c"),
    "ujmij_koszt_samochodu": Wpis("cit", "5c"),
    "ujmij_zly_dlug": Wpis("cit", "5c"),
    "ustaw_dane_samochodu": Wpis("srodki_trwale", "4"),
    # Zatwierdzenie naprawy limitu z podglądu: okno, strona i CLI wołają tę samą usługę (`ksiegi amortyzacja limit-samochodu --zatwierdz`).
    "zatwierdz_naprawe_limitu_samochodu": Wpis("srodki_trwale", "4"),
    "potwierdz_stawke_cit": Wpis("cit", "5c"),
    "ustaw_dzialalnosc_art38ae_cit": Wpis("cit", "5c"),
    "zapisz_kurs_roku_art38ae_cit": Wpis("cit", "5c"),
    # Zeznanie CIT-8 na ekranie „Podatek CIT” (etap 4): okno, strona i CLI wołają te same funkcje.
    "odpowiedz_cit8": Wpis("cit", "4"),
    "zapisz_xml_cit8": Wpis("cit", "4"),
    "zapisz_strate_cit8": Wpis("cit", "4"),
    "odlicz_strate_cit8": Wpis("cit", "4"),
    "usun_odliczenie_straty_cit8": Wpis("cit", "4"),
    "usun_strate_cit8": Wpis("cit", "4"),
    "dodaj_rachunek": Wpis("rachunki_bankowe", "5"),
    "ustaw_rachunek_domyslny": Wpis("rachunki_bankowe", "5"),
    "dezaktywuj_rachunek": Wpis("rachunki_bankowe", "5"),
    "ustaw_walute_rachunku": Wpis("rachunki_bankowe", "5"),
    "eksportuj_sprawozdanie": Wpis("sprawozdanie", "5"),
    "eksportuj_sprawozdanie_xml": Wpis("sprawozdanie", "5"),
    "zapisz_zatrudnienie": Wpis("sprawozdanie", "5"),
    "ustaw_status_roku_poprzedniego": Wpis("sprawozdanie", "5"),
    "zapisz_podpis": Wpis("sprawozdanie", "5"),
    "zapisz_teksty_sprawozdania": Wpis("sprawozdanie", "5"),
    "wydruk_dokumentacji_polityki": Wpis("sprawozdanie", "5"),
    "wydruk_dziennika": Wpis("ksiegi_dziennik", "5"),
    "ustal_osobe_odpowiedzialna": Wpis("ksiegi_dziennik", "5"),
    # Dziennik spółki: dekret, storno czerwone i bilans otwarcia; okno i strona wołają te same adaptery co CLI.
    "zaksieguj_dekret": Wpis("ksiegi_dziennik", "5"),
    "stornuj_dekret": Wpis("ksiegi_dziennik", "5"),
    # Wycofanie wiersza VAT zakupu po stornie dekretu: ten sam ekran co storno, okno, strona i CLI `ksiegi dekret wycofaj-vat`.
    "wycofaj_wiersz_vat_zakupu": Wpis("ksiegi_dziennik", "5"),
    "uzupelnij_dowod_dekretu": Wpis("ksiegi_dziennik", "5"),
    "wprowadz_bilans_otwarcia": Wpis("ksiegi_dziennik", "5"),
    # Rozrachunki spółki: otwarcie zapisu jako rozrachunku. Okno, strona i CLI wołają te same adaptery;
    # `rozlicz_rozrachunek` i `cofnij_rozliczenie` mają wpisy przy banku, a woła je też dziennik.
    "otworz_rozrachunek": Wpis("ksiegi_dziennik", "5"),
    # Stawka bilansowa składnika: ekran dziennika spółki, pole ID składnika (ten sam zapis co CLI).
    "ustal_stawke_amortyzacji_bilansowej": Wpis("ksiegi_dziennik", "5"),
    # Plan kont spółki: okno, strona i CLI `ksiegi konto …` wołają te same adaptery.
    "zasiej_plan_kont": Wpis("ksiegi_plan_kont", "5"),
    "dodaj_konto": Wpis("ksiegi_plan_kont", "5"),
    "zamknij_konto": Wpis("ksiegi_plan_kont", "5"),
    "ustaw_znacznik_jpk_kr": Wpis("ksiegi_plan_kont", "5"),
    "ustaw_konto_sprawozdania": Wpis("ksiegi_plan_kont", "5"),
    # Polityka rachunkowości spółki: okno i strona, ta sama usługa co `ksiegi polityka ustal`.
    "ustal_polityke_rachunkowosci": Wpis("ksiegi_polityka", "5"),
    "zrob_kopie_zapasowa": Wpis("centrum_backup", "5"),
    "ponow_zalegle_pliki": Wpis("centrum_diagnostyka", "1e"),
    "testuj_odtworzenie_kopii": Wpis("centrum_backup", "5"),
    "wyslij_kopie_do_celow": Wpis("centrum_backup", "5"),
    "wyslij_pliki_do_celow": Wpis("centrum_backup", "5"),
    "zapisz_ustawienia_firmy": Wpis("centrum_ustawienia_firmy", "5"),
    "zapisz_zmiane_danych_podmiotu": Wpis("centrum_ustawienia_firmy", "5"),
    "zapisz_decyzje_podatku_lokalnego": Wpis("podatki_lokalne", "3"),
    "zapisz_czynnosc_cywilnoprawna": Wpis("czynnosci_cywilnoprawne", "3"),
    # Wycofanie czynności PCC: ten sam ekran i etap co zapis, trasa `/czynnosci-cywilnoprawne/wycofaj`.
    "wycofaj_czynnosc_cywilnoprawna": Wpis("czynnosci_cywilnoprawne", "3"),
    "zapisz_kalendarz": Wpis("skrzynka", "1e"),
    "zmien_srodowisko_ksef": Wpis("ustawienia", "5"),
    # Sprawdzenie nowej wersji: okno, strona i konsola wołają tę samą
    # funkcję; na stronie sieć idzie przez kolejkę workera.
    "sprawdz_aktualizacje_programu": Wpis("ustawienia", "5"),
    # Kopia przed aktualizacją: okno i strona wołają tę samą funkcję co
    # `aktualizacja kopia` w konsoli (lokalnie, bez sieci — jak kopia
    # na ekranie Backup).
    "zrob_kopie_przed_aktualizacja": Wpis("ustawienia", "5"),
    "wniosek_certyfikat_ksef": Wpis("ustawienia", "5"),
    # Import historii z innego programu (FA(3) do rejestru `faktura_import`).
    "zatwierdz_import_faktur": Wpis("import_historii", "5"),
    # Ewidencja przychodów ryczałtowca i JPK_EWP(4): okno, strona i CLI wołają te same funkcje.
    "dodaj_przychod_ryczalt": Wpis("ryczalt", "2"),
    "skoryguj_przychod_ryczalt": Wpis("ryczalt", "2"),
    "ustaw_najem_prywatny_ryczalt": Wpis("ryczalt", "2"),
    "ustaw_dane_kontrahenta_ryczalt": Wpis("ryczalt", "2"),
    "zapisz_jpk_ewp": Wpis("ryczalt", "2"),
    "potwierdz_przychod_roku_ryczalt": Wpis("ryczalt", "2"),
    # Estoński CIT: okno, strona i CLI `estonski` wołają te same funkcje adaptera.
    "zapisz_oswiadczenia_estonski": Wpis("estonski", "5e"),
    "zapisz_status_roku_estonski": Wpis("estonski", "5e"),
    "zloz_zawiadomienie_estonski": Wpis("estonski", "5e"),
    "dodaj_podstawe_estonski": Wpis("estonski", "5e"),
    "zaplac_podstawe_estonski": Wpis("estonski", "5e"),
    "usun_podstawe_estonski": Wpis("estonski", "5e"),
    "cofnij_wplate_estonski": Wpis("estonski", "5e"),
    "cit8e_estonski": Wpis("estonski", "5e"),
    # Wspólnicy spółki cywilnej: dopisanie wspólnika i policzenie zaliczek za miesiąc (okno, strona, CLI).
    "dodaj_wspolnika_spolki": Wpis("wspolnicy_spolki", "5"),
    "policz_zaliczki_wspolnikow": Wpis("wspolnicy_spolki", "5"),
    "cofnij_zaliczki_wspolnikow": Wpis("wspolnicy_spolki", "5"),
    "popraw_wspolnika_spolki": Wpis("wspolnicy_spolki", "5"),
    "zakoncz_wspolnika_spolki": Wpis("wspolnicy_spolki", "5"),
    "usun_wspolnika_spolki": Wpis("wspolnicy_spolki", "5"),
    "zapisz_skladki_wspolnika_spolki": Wpis("wspolnicy_spolki", "5"),
    # Wspólnik jednoosobowej spółki z o.o.: panel Podatki pod zgłoszeniami ZUS (wpis, wykreślenie, tytuł składek).
    "zapisz_okres_wspolnika": Wpis("podatki", "w3"),
    "zamknij_okres_wspolnika": Wpis("podatki", "w3"),
    "popraw_okres_wspolnika": Wpis("podatki", "w3"),
    "usun_okres_wspolnika": Wpis("podatki", "w3"),
    "ustaw_tytul_skladek_wspolnika": Wpis("podatki", "w3"),
    "ustaw_chorobowa_wspolnika": Wpis("podatki", "w3"),
    "zeznanie_pit28_ryczalt_xml": Wpis("ryczalt", "2"),
    # Zwolnienie SME (art. 113b VAT): numer EX, kurs EBC i informacja kwartalna; okno, strona i CLI wołają te same funkcje.
    "zapisz_zwolnienie_sme": Wpis("sme", "5"),
    "rezygnuj_zwolnienie_sme": Wpis("sme", "5"),
    "zapisz_kurs_euro_sme": Wpis("sme", "5"),
    "zapisz_kurs_waluty_sme": Wpis("sme", "5"),
    "popraw_kurs_waluty_sme": Wpis("sme", "5"),
    "popraw_kurs_euro_sme": Wpis("sme", "5"),
    "ustaw_uprzednie_powiadomienie_sme": Wpis("sme", "5"),
    "dezaktywuj_numer_ex_sme": Wpis("sme", "5"),
    "wydruk_informacji_sme": Wpis("sme", "5"),
    "zapisz_zlozenie_informacji_sme": Wpis("sme", "5"),
}



#: Funkcje, które heurystyka nie wykrywa, a mutują (powód obowiązkowy).
#: Heurystyka łapie zapisy plików i transakcje do dwóch poziomów w głąb.
DODATKOWE_MUTUJACE: dict[str, str] = {
    # Eksport rejestru VAT zapisuje plik przez `core.pliki.zapisz_atomowo` (plik tymczasowy i `os.replace`);
    # heurystyka zna tylko `open("w")` i `write_bytes`, a zapis atomowy leży za dwoma poziomami wywołań.
    "eksportuj_rejestr_vat": "zapis pliku rejestru VAT przez `core.pliki.zapisz_atomowo`, którego heurystyka nie widzi",
    # Zapis pliku zgłoszenia idzie przez `zgloszenie_zus` -> `zgloszenie_do_ubezpieczen` -> `_zapisz_zgloszenie`;
    # heurystyka sięga dwóch poziomów w głąb, a zapis pliku jest na trzecim.
    "zapisz_zgloszenie_zus": "zapis pliku KEDU w dane/eksport przez usługę zgloszenie_zus",
    "drukuj_ksiege": "zapis PDF w 20_BIEZACE przez `kpir_wydruk.zbuduj_pdf`; heurystyka nie widzi zapisu w bibliotece PDF",
    "pdf_faktury_rr": "zapis PDF faktury VAT RR w 20_BIEZACE/<rok>/vat-rr przez bibliotekę PDF; heurystyka nie widzi zapisu",
    # Zapis DRA idzie zapisz_dra_kedu -> zapisz_dra -> _droga_dra -> dra_kedu -> _zapisz_atomowo: plik jest na czwartym
    # poziomie, poza zasięgiem heurystyki.
    "zapisz_dra_kedu": "zapis pliku KEDU DRA w 20_BIEZACE/<rok>/zus przez usługę zapisz_dra (czwarty poziom)",
}

#: Podglądy, które liczą skutek w `uslugi.plan_zmiany.proba`. Próba zawsze się wycofuje, więc nic nie zapisują, a
#: heurystyka widzi w nich `transakcja` i zalicza je do zapisów. Wpis ma powód, a klasyfikator odejmuje go od wyniku.
PODGLADY_W_PROBIE: dict[str, str] = {
    "pobierz_widok_miesiaca": "liczy skutek w uslugi.plan_zmiany.proba, która zawsze się wycofuje",
}

#: Mutujące adaptery bez ekranu na stronie, z powodem. Strona nie zakłada podmiotów:
#: centrum pokazuje procedurę CLI, a zakładanie działa przed łączem (okno startu).
BEZ_STRONY: dict[str, str] = {
    "zapisz_daty_interpretacji": "trasa w F23",
    "zaloz_podmiot": "strona nie zakłada podmiotów; centrum pokazuje procedurę `podmiot zaloz`, okno startu zakłada przez adapter",
    "dodaj_regule_konta": "regułę zapisuje przyjęcie paczki, a listę obsługuje CLI",
    "zapisz_decyzje_paczki": "ekran Do przyjęcia dochodzi osobno, z oknem paczki",
    "przyjmij_pozycje_paczki": "ekran Do przyjęcia dochodzi osobno, z oknem paczki",
    "zapisz_odpowiedz_sytuacji": "strona nie ma jeszcze ekranu sytuacji; zapis idzie przez `sytuacje odpowiedz`",
    "zapisz_decyzje_sytuacji": "strona nie ma jeszcze ekranu sytuacji; zapis idzie przez `sytuacje wybierz|odloz|nie-dotyczy|zakoncz`",
    "usun_regule_konta": "regułę zapisuje przyjęcie paczki, a listę obsługuje CLI",
}

#: Funkcja adaptera, której wariantu na stronie nie ma pod tą nazwą: zastępca jest
#: osobną funkcją adaptera (np. bajty z przeglądarki zamiast ścieżki z okna). Test
#: zamknięcia ekranu żąda wtedy wpięcia i testu ZASTĘPCY, nie oryginału.
ZASTAPIONE_NA_STRONIE: dict[str, str] = {
    "zarejestruj_zalacznik_roczny": "zarejestruj_zalacznik_roczny_z_bajtow",
    "importuj_csv_wyciagu": "importuj_csv_wyciagu_z_bajtow",
    "importuj_mt940_wyciagu": "importuj_mt940_z_bajtow",
}
