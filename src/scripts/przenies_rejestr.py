"""Przenosi stary rejestr reguł do danych przepisów .

Stary rejestr `eliczydlo.podatki.rejestr_regul` tylko się czyta. Skrypt dopisuje na końcu
`eliczydlo/przepisy/dane/<modul>.toml` i `eliczydlo/przepisy/akty.toml` nowe wpisy oraz
zapisuje `tests/dane/przepisy/stare_klucze.tsv`. Klucze, które są już w danych z wcześniejszych
kroków, zostają nietknięte. Bieg jest jednorazowy: gdy plik zestawienia istnieje, skrypt się kończy.

Uruchomienie z katalogu z `src/`, z `ELICZYDLO_AKTY_ELI` ustawioną na katalog tekstów aktów:
`PYTHONPATH=. python3 scripts/przenies_rejestr.py`.
"""

from __future__ import annotations

import json
import os
import sys
import tomllib
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from eliczydlo.podatki import rejestr_regul as stary
from eliczydlo.przepisy.gramatyka import JEDNOSTKA

SRC = Path(__file__).resolve().parents[1]
PRZEPISY = SRC / "eliczydlo" / "przepisy"
DANE = PRZEPISY / "dane"
AKTY_PLIK = PRZEPISY / "akty.toml"
ZESTAWIENIE = SRC / "tests" / "dane" / "przepisy" / "stare_klucze.tsv"
#: Ta sama zmienna co w `akty_eli.py`: katalog tekstów aktów z `meta.json` i `tekst.txt`.
ZMIENNA_KATALOGU = "ELICZYDLO_AKTY_ELI"

RYCZALT_TABELA = "ryczalt.stawki_przychodow"
WYKAZ_TABELA = "pit.wykaz_stawek_amortyzacyjnych"
WYKAZ_STARY = "WYKAZ_STAWEK_AMORTYZACYJNYCH"
WYKAZ_OD = stary.WYKAZ_STAWEK_OBOWIAZUJE_OD

# Stary klucz -> nowy klucz, jednostka, nazwa. Jednostka to nazwa z `silnik.kwoty.Jednostka`.
FAKTY = """
vat_prezent_limit_roczny_ewidencja|vat.prezent_limit_roczny_ewidencja|ZL|Limit roczny prezentów o małej wartości przy prowadzonej ewidencji
vat_prezent_limit_jednostkowy|vat.prezent_limit_jednostkowy|ZL|Limit jednostkowej ceny nabycia prezentu bez podatku
kasy_limit_sprzedazy_konsumentom|kpir.kasy_limit_sprzedazy_konsumentom|ZL|Limit sprzedaży konsumentom bez kasy rejestrującej w roku
swiadczenie_rodzicielskie_miesieczne|place.swiadczenie_rodzicielskie_miesieczne|ZL|Miesięczne świadczenie rodzicielskie
pit_liniowy_stawka|pit.liniowy_stawka|ULAMEK|Stawka podatku liniowego
skladka_zdrowotna_stawka|zus.skladka_zdrowotna_stawka|ULAMEK|Stawka składki zdrowotnej
skladka_zdrowotna_stawka_ogolna|zus.skladka_zdrowotna_stawka_ogolna|ULAMEK|Ogólna stawka składki zdrowotnej
skladka_zdrowotna_minimum|zus.skladka_zdrowotna_minimum|ZL|Minimalna miesięczna składka zdrowotna
podstawa_minimalna_skladki_zdrowotnej|zus.podstawa_minimalna_skladki_zdrowotnej|ZL|Minimalna miesięczna podstawa składki zdrowotnej
minimalne_wynagrodzenie|rdzen.minimalne_wynagrodzenie|ZL|Minimalne wynagrodzenie za pracę
minimalna_stawka_godzinowa|rdzen.minimalna_stawka_godzinowa|ZL|Minimalna stawka godzinowa
skladka_zdrowotna_limit_odliczenia_roczny|pit.skladka_zdrowotna_limit_odliczenia|ZL|Roczny limit odliczenia składki zdrowotnej
zus_prognozowane_wynagrodzenie|zus.prognozowane_wynagrodzenie|ZL|Prognozowane przeciętne wynagrodzenie
zus_kwota_ograniczenia_rocznej|zus.kwota_ograniczenia_rocznej|ZL|Kwota ograniczenia rocznej podstawy wymiaru składek
zus_stawka_emerytalna|zus.stawka_emerytalna|ULAMEK|Stawka składki emerytalnej
zus_stawka_rentowa|zus.stawka_rentowa|ULAMEK|Stawka składki rentowej
zus_stawka_chorobowa|zus.stawka_chorobowa|ULAMEK|Stawka składki chorobowej
zus_najwyzsza_stopa_wypadkowa|rdzen.wypadkowa_najwyzsza_stopa_grup|ULAMEK|Najwyższa stopa procentowa składki wypadkowej grup
zus_stopa_wypadkowa_min|zus.stopa_wypadkowa_min|ULAMEK|Najniższa stopa składki wypadkowej
zus_stopa_wypadkowa_max|zus.stopa_wypadkowa_max|ULAMEK|Najwyższa stopa składki wypadkowej
zus_udzial_emerytalny_ubezpieczonego|zus.udzial_emerytalny_ubezpieczonego|ULAMEK|Udział ubezpieczonego w składce emerytalnej
zus_udzial_emerytalny_platnika|zus.udzial_emerytalny_platnika|ULAMEK|Udział płatnika w składce emerytalnej
zus_udzial_rentowy_ubezpieczonego|zus.udzial_rentowy_ubezpieczonego|ULAMEK|Udział ubezpieczonego w składce rentowej
zus_udzial_rentowy_platnika|zus.udzial_rentowy_platnika|ULAMEK|Udział płatnika w składce rentowej
fp_stawka|rdzen.fp_stawka|ULAMEK|Stawka składki na Fundusz Pracy
fs_stawka|rdzen.fs_stawka|ULAMEK|Stawka składki na Fundusz Solidarnościowy
fgsp_stawka|rdzen.fgsp_stawka|ULAMEK|Stawka składki na Fundusz Gwarantowanych Świadczeń Pracowniczych
zus_mzp_limit_rocznej_bazy|zus.mzp_limit_rocznej_bazy|ZL|Roczny limit przychodu dla Małego ZUS Plus
ryczalt_zdrowotna_odliczenie_udzial|ryczalt.zdrowotna_odliczenie_udzial|ULAMEK|Udział składki zdrowotnej odliczany od przychodu ryczałtowca
ryczalt_zdrowotna_prog_niski|ryczalt.zdrowotna_prog_niski|ZL|Niski próg przychodu dla składki zdrowotnej ryczałtowca
ryczalt_zdrowotna_prog_wysoki|ryczalt.zdrowotna_prog_wysoki|ZL|Wysoki próg przychodu dla składki zdrowotnej ryczałtowca
ryczalt_zdrowotna_procent_niski|ryczalt.zdrowotna_procent_niski|ULAMEK|Procent przeciętnego wynagrodzenia dla niskiego przedziału składki
ryczalt_zdrowotna_procent_sredni|ryczalt.zdrowotna_procent_sredni|ULAMEK|Procent przeciętnego wynagrodzenia dla średniego przedziału składki
ryczalt_zdrowotna_procent_wysoki|ryczalt.zdrowotna_procent_wysoki|ULAMEK|Procent przeciętnego wynagrodzenia dla wysokiego przedziału składki
ryczalt_zdrowotna_przecietne_iv_kw|ryczalt.zdrowotna_przecietne_iv_kw|ZL|Przeciętne wynagrodzenie z IV kwartału dla składki ryczałtowca
limit_zwolnienia_vat_art113|vat.limit_zwolnienia|ZL|Roczny limit zwolnienia podmiotowego z VAT
vat_stawka_podstawowa|vat.stawka_podstawowa|ULAMEK|Stawka podstawowa VAT
zus_preferencyjne_minimum_udzial|zus.preferencyjna_podstawa_udzial|ULAMEK|Najniższa podstawa składek preferencyjnych jako udział w minimalnym wynagrodzeniu
ulga_na_start_limit_miesiecy|zus.ulga_na_start_okres|MIESIACE|Okres ulgi na start bez obowiązkowych ubezpieczeń społecznych
zdrowotna_wspolnika_procent_przecietnego|zus.zdrowotna_wspolnika_procent_przecietnego|ULAMEK|Procent przeciętnego wynagrodzenia dla składki zdrowotnej wspólnika
pit_skala_stawka_i|pit.skala_stawka_i|ULAMEK|Stawka pierwszego przedziału skali podatkowej
pit_skala_stawka_ii|pit.skala_stawka_ii|ULAMEK|Stawka drugiego przedziału skali podatkowej
pit_skala_prog|pit.skala_prog|ZL|Próg pierwszego przedziału skali podatkowej
ryczalt_prog_pkt_4|ryczalt.prog_pkt_4|ZL|Próg przychodów dla stawek z punktu 4 ryczałtu
pit_skala_kwota_zmniejszajaca_roczna|pit.skala_kwota_zmniejszajaca|ZL|Kwota zmniejszająca podatek według skali
pit_ikze_limit_jdg|pit.ikze_limit_jdg|ZL|Roczny limit wpłat na IKZE przedsiębiorcy
pit_ulga_dziecko_kwota_1_2|pit.ulga_dziecko_kwota_1_2|ZL|Miesięczna ulga na dziecko, pierwsze i drugie dziecko
pit_ulga_dziecko_kwota_3|pit.ulga_dziecko_kwota_3|ZL|Miesięczna ulga na trzecie dziecko
pit_ulga_dziecko_kwota_4|pit.ulga_dziecko_kwota_4|ZL|Miesięczna ulga na czwarte i kolejne dziecko
pit_ulga_dziecko_prog_malzenski|pit.ulga_dziecko_prog_malzenski|ZL|Próg dochodu dla ulgi na dziecko, małżonkowie
pit_ulga_dziecko_prog_samotny|pit.ulga_dziecko_prog_samotny|ZL|Próg dochodu dla ulgi na dziecko, samotni rodzice
pit_internet_limit|pit.internet_limit|ZL|Limit ulgi internetowej
pit_darowizna_procent|pit.darowizna_procent|ULAMEK|Procent dochodu, do którego odlicza się darowizny
pit2021_stawka_i|pit.stawka_i_2021|ULAMEK|Pierwsza stawka skali według brzmienia z 31.12.2021
pit2021_stawka_ii|pit.stawka_ii_2021|ULAMEK|Druga stawka skali według brzmienia z 31.12.2021
pit2021_prog|pit.prog_2021|ZL|Górna granica pierwszego przedziału skali w 2021 r.
pit2021_kwota_zmniejszajaca_roczna|pit.kwota_zmniejszajaca_2021|ZL|Kwota zmniejszająca podatek w 2021 r.
kup_podstawowe|pit.kup_podstawowe|ZL|Kwota podstawowych kosztów uzyskania przychodu
kup_podwyzszone|pit.kup_podwyzszone|ZL|Kwota podwyższonych kosztów uzyskania przychodu
kup_procent_zlecenia|pit.kup_procent_zlecenia|ULAMEK|Procent kosztów uzyskania przy umowie zlecenia
ryczalt_zlecenia_stawka|pit.ryczalt_zlecenia_stawka|ULAMEK|Stawka ryczałtu od umowy zlecenia
ryczalt_zlecenia_prog|pit.ryczalt_zlecenia_prog|ZL|Próg należności dla ryczałtu od umowy zlecenia
pit_zryczalt_30a_stawka|pit.zryczalt_30a_stawka|ULAMEK|Stawka zryczałtowanego podatku z art. 30a
zwolnienie_mlodych_limit|pit.zwolnienie_mlodych_limit|ZL|Roczny limit przychodu dla zwolnienia młodych
zwolnienie_mlodych_wiek|pit.zwolnienie_mlodych_wiek|LATA|Wiek granicy zwolnienia młodych
zwolnienie_powrot_lat|pit.zwolnienie_powrot_lat|LATA|Liczba lat zwolnienia po powrocie z zagranicy
zwolnienie_rodzina_dzieci|pit.zwolnienie_rodzina_dzieci|SZTUKI|Liczba dzieci uprawniająca do zwolnienia rodzinnego
zwolnienie_emeryt_wiek_kobieta|pit.zwolnienie_emeryt_wiek_kobieta|LATA|Wiek granicy zwolnienia emerytów, kobieta
zwolnienie_emeryt_wiek_mezczyzna|pit.zwolnienie_emeryt_wiek_mezczyzna|LATA|Wiek granicy zwolnienia emerytów, mężczyzna
samochod_prywatny_do_60kw|pit.samochod_prywatny_do_60kw|ZL|Miesięczna kwota za prywatny samochód do 60 kW
samochod_prywatny_pozostale|pit.samochod_prywatny_pozostale|ZL|Miesięczna kwota za prywatny samochód pozostały
kup_procent_tworca|pit.kup_procent_tworca|ULAMEK|Procent kosztów uzyskania przy prawach autorskich
wniosek_31c_prog_dochodu|pit.wniosek_31c_prog_dochodu|ZL|Próg dochodu u płatnika dla wniosku z art. 31c
pit2_dzielnik_1|pit.dzielnik_pit2_1|SZTUKI|Dzielnik kwoty zmniejszającej, pierwszy przypadek
pit2_dzielnik_2|pit.dzielnik_pit2_2|SZTUKI|Dzielnik kwoty zmniejszającej, drugi przypadek
pit2_dzielnik_3|pit.dzielnik_pit2_3|SZTUKI|Dzielnik kwoty zmniejszającej, trzeci przypadek
pit_danina_solidarnosciowa_prog|pit.danina_solidarnosciowa_prog|ZL|Próg dochodu daniny solidarnościowej
pit_danina_solidarnosciowa_stawka|pit.danina_solidarnosciowa_stawka|ULAMEK|Stawka daniny solidarnościowej
pit_strata_udzial_roczny|pit.strata_udzial_roczny|ULAMEK|Udział straty odliczany w roku
pit_strata_limit_jednorazowy|pit.strata_limit_jednorazowy|ZL|Limit jednorazowego odliczenia straty
pit_strata_lata|pit.strata_lata|LATA|Liczba lat odliczenia straty
chorobowe_limit_dni|place.chorobowe_limit_dni|DNI|Limit dni zasiłku chorobowego w roku kalendarzowym
chorobowe_limit_dni_po_50|place.chorobowe_limit_dni_po_50|DNI|Limit dni zasiłku chorobowego w roku po 50 roku życia
cit_strata_udzial_roczny|cit.strata_udzial_roczny|ULAMEK|Udział straty odliczany w roku, CIT
cit_strata_limit_jednorazowy|cit.strata_limit_jednorazowy|ZL|Limit jednorazowego odliczenia straty, CIT
cit_strata_lata|cit.strata_lata|LATA|Liczba lat odliczenia straty, CIT
cit_stawka_podstawowa|cit.stawka_podstawowa|ULAMEK|Podstawowa stawka CIT
cit_stawka_obnizona|cit.stawka_obnizona|ULAMEK|Obniżona stawka CIT
cit_limit_przychodow_euro|cit.limit_przychodow_euro|EUR|Limit przychodów dla obniżonej stawki CIT
cit_art38ae_prog_przychodow_euro|cit.art38ae_prog_przychodow_euro|EUR|Próg przychodów dla art. 38ae CIT
cit_art38ae_prog_grupy_euro|cit.art38ae_prog_grupy_euro|EUR|Próg przychodów grupy dla art. 38ae CIT
uor_mikro_aktywa_zl|ksiegi.mikro_aktywa_zl|ZL|Suma aktywów jednostki mikro
uor_mikro_przychody_zl|ksiegi.mikro_przychody_zl|ZL|Przychody jednostki mikro
uor_mikro_zatrudnienie|ksiegi.mikro_zatrudnienie|SZTUKI|Zatrudnienie jednostki mikro
uor_mala_aktywa_zl|ksiegi.mala_aktywa_zl|ZL|Suma aktywów małej jednostki
uor_mala_przychody_zl|ksiegi.mala_przychody_zl|ZL|Przychody małej jednostki
uor_mala_zatrudnienie|ksiegi.mala_zatrudnienie|SZTUKI|Zatrudnienie małej jednostki
uor_badanie_aktywa_euro|ksiegi.badanie_aktywa_euro|EUR|Aktywa jednostki podlegającej badaniu
uor_badanie_przychody_euro|ksiegi.badanie_przychody_euro|EUR|Przychody jednostki podlegającej badaniu
uor_badanie_zatrudnienie|ksiegi.badanie_zatrudnienie|SZTUKI|Zatrudnienie jednostki podlegającej badaniu
cit_prog_nie_wplacania_zaliczki|cit.prog_nie_wplacania_zaliczki|ZL|Próg niewpłacania zaliczki CIT
maly_podatnik_pit_euro|pit.maly_podatnik_euro|EUR|Próg małego podatnika PIT
maly_podatnik_vat_euro|vat.maly_podatnik_euro|EUR|Próg małego podatnika VAT
maly_podatnik_vat_posrednik_euro|vat.maly_podatnik_posrednik_euro|EUR|Próg małego podatnika VAT przy pośrednictwie
vat_kwartalny_ryczalt_spolki_euro|vat.kwartalny_ryczalt_spolki_euro|EUR|Próg rozliczania VAT kwartalnie dla spółki
sme_limit_obrotu_ue|vat.sme_limit_obrotu_ue|EUR|Limit obrotu w procedurze SME
oss_prog_sprzedazy_eur|vat.oss_prog_sprzedazy_eur|EUR|Próg sprzedaży wysyłkowej dla OSS w euro
oss_prog_sprzedazy_pln|vat.oss_prog_sprzedazy_pln|ZL|Próg sprzedaży wysyłkowej dla OSS w złotych
vat_stawka_obnizona_8|vat.stawka_obnizona_8|ULAMEK|Stawka obniżona 8 procent
vat_zwrot_rolnik_stawka|vat.zwrot_rolnik_stawka|ULAMEK|Stawka zwrotu rolnikowi ryczałtowemu
vat_stawka_obnizona_5|vat.stawka_obnizona_5|ULAMEK|Stawka obniżona 5 procent
vat_lata_korekty_srodka|vat.lata_korekty_srodka|LATA|Liczba lat korekty odliczenia od środka trwałego
vat_lata_korekty_nieruchomosci|vat.lata_korekty_nieruchomosci|LATA|Liczba lat korekty odliczenia od nieruchomości
vat_miesiecy_korekty_7c|vat.miesiecy_korekty_7c|MIESIACE|Liczba miesięcy korekty z art. 91 ust. 7c
vat_prog_proporcji_100|vat.prog_proporcji_100|ULAMEK|Próg proporcji uprawniający do pełnego odliczenia
vat_prog_proporcji_0|vat.prog_proporcji_0|ULAMEK|Próg proporcji wykluczający odliczenie
vat_prog_nieodliczonego_ust10|vat.prog_nieodliczonego_ust10|ZL|Próg nieodliczonego VAT z art. 90 ust. 10
vat_prog_obrotu_ust8|vat.prog_obrotu_ust8|ZL|Próg obrotu poprzedniego roku z art. 90 ust. 8
vat_udzial_pojazdu_mieszanego|vat.udzial_pojazdu_mieszanego|ULAMEK|Udział VAT z pojazdu używanego poza działalnością
vat_prog_korygowania_srodka|vat.prog_korygowania_srodka|ZL|Wartość początkowa środka trwałego uruchamiająca korektę
vat_miesiecy_korekty_pojazdu|vat.miesiecy_korekty_pojazdu|MIESIACE|Liczba miesięcy korekty dla pojazdu
vat_prog_pojazdu_ust6|vat.prog_pojazdu_ust6|ZL|Wartość pojazdu z art. 90b ust. 6
vat_miesiecy_pojazdu_ust6|vat.miesiecy_pojazdu_ust6|MIESIACE|Liczba miesięcy korekty dla pojazdu z art. 90b ust. 6
vat_prog_mpp_brutto|vat.prog_mpp_brutto|ZL|Kwota należności brutto powyżej której stosuje się MPP
vat_zaplata_poza_mpp_stawka|vat.zaplata_poza_mpp_stawka|ULAMEK|Stawka zapłaty poza MPP
vat_rachunek_prog_udzialu_mpp|vat.rachunek_prog_udzialu_mpp|ULAMEK|Próg udziału MPP przy rachunku
vat_rachunek_dzielnik_obnizenia|vat.rachunek_dzielnik_obnizenia|SZTUKI|Dzielnik obniżenia przy rachunku
prawo_przedsiebiorcow_prog_transakcji|faktury.prawo_przedsiebiorcow_prog_transakcji|ZL|Próg jednorazowej wartości transakcji z Prawa przedsiębiorców
odsetki_handlowe_stopa|faktury.odsetki_handlowe_stopa|ULAMEK|Stopa odsetek za opóźnienie w transakcjach handlowych
ppk_wplata_pracodawcy_stawka|place.ppk_wplata_pracodawcy_stawka|ULAMEK|Wpłata podstawowa PPK podmiotu zatrudniającego
ppk_wplata_uczestnika_stawka|place.ppk_wplata_uczestnika_stawka|ULAMEK|Wpłata podstawowa PPK uczestnika
amort_degresywna_wspolczynnik|pit.amort_degresywna_wspolczynnik|ULAMEK|Współczynnik degresywnej amortyzacji, PIT
amort_degresywna_wspolczynnik_cit|cit.amort_degresywna_wspolczynnik|ULAMEK|Współczynnik degresywnej amortyzacji, CIT
amort_jednorazowy_limit_euro|pit.amort_jednorazowy_limit_euro|EUR|Limit jednorazowych odpisów amortyzacyjnych w euro
amort_jednorazowy_prog_zl|pit.amort_jednorazowy_prog_zl|ZL|Próg wyłączenia z limitu jednorazowych odpisów
amort_zmiana_stawki_od_roku|pit.amort_zmiana_stawki_od_roku|SZTUKI|Rok, od którego zmienia się stawki amortyzacyjne
amort_podwyzszenie_budynki_pogorszone|pit.amort_podwyzszenie_budynki_pogorszone|ULAMEK|Współczynnik podwyższenia dla budynków w pogorszonym stanie
amort_podwyzszenie_budynki_zle|pit.amort_podwyzszenie_budynki_zle|ULAMEK|Współczynnik podwyższenia dla budynków w złym stanie
amort_podwyzszenie_intensywne|pit.amort_podwyzszenie_intensywne|ULAMEK|Współczynnik podwyższenia przy intensywnym użytkowaniu
amort_podwyzszenie_szybki_postep|pit.amort_podwyzszenie_szybki_postep|ULAMEK|Współczynnik podwyższenia przy szybkim postępie technicznym
samochod_limit_kat_a|pit.samochod_limit_kat_a|ZL|Limit kosztów samochodu elektrycznego lub wodorowego, PIT
samochod_limit_kat_b|pit.samochod_limit_kat_b|ZL|Limit kosztów samochodu o niskiej emisji, PIT
samochod_limit_kat_c|pit.samochod_limit_kat_c|ZL|Limit kosztów pozostałego samochodu osobowego, PIT
samochod_limit_kat_c_przed_2026|pit.samochod_limit_kat_c_przed_2026|ZL|Limit kosztów samochodu osobowego według brzmienia sprzed 2026 r.
samochod_limit_ubezpieczenie|pit.samochod_limit_ubezpieczenie|ZL|Limit składek na ubezpieczenie samochodu
samochod_udzial_wylaczony_46a|pit.samochod_udzial_wylaczony_46a|ULAMEK|Udział samochodu wyłączony z kosztów w użytku mieszanym
samochod_udzial_poza_majatkiem|pit.samochod_udzial_poza_majatkiem|ULAMEK|Udział kosztów samochodu spoza majątku firmy
cit_samochod_limit_kat_a|cit.samochod_limit_kat_a|ZL|Limit kosztów samochodu elektrycznego lub wodorowego, CIT
cit_samochod_limit_kat_b|cit.samochod_limit_kat_b|ZL|Limit kosztów samochodu o niskiej emisji, CIT
cit_samochod_limit_kat_c|cit.samochod_limit_kat_c|ZL|Limit kosztów pozostałego samochodu osobowego, CIT
cit_samochod_limit_kat_c_przed_2026|cit.samochod_limit_kat_c_przed_2026|ZL|Limit kosztów samochodu osobowego według brzmienia sprzed 2026 r., CIT
cit_samochod_udzial_wylaczony_51|cit.samochod_udzial_wylaczony_51|ULAMEK|Udział samochodu wyłączony z kosztów w użytku mieszanym, CIT
cit_zle_dlugi_lat_od_faktury|cit.zle_dlugi_lat_od_faktury|LATA|Liczba lat od końca roku wystawienia faktury dla złych długów
korekta_prog_uzasadnienia|ordynacja.korekta_prog_uzasadnienia|ZL|Próg wartości korekty wymagający uzasadnienia
przedawnienie_zobowiazania_lat|ordynacja.przedawnienie_zobowiazania_lat|LATA|Okres przedawnienia zobowiązania podatkowego
przedawnienie_skladek_lat|zus.przedawnienie_skladek_lat|LATA|Okres przedawnienia składek
zwrot_nadplaty_miesiecy_korekta|ordynacja.zwrot_nadplaty_miesiecy_korekta|MIESIACE|Liczba miesięcy na zwrot nadpłaty po korekcie
zwrot_nadplaty_miesiecy_zlozenia|ordynacja.zwrot_nadplaty_miesiecy_zlozenia|MIESIACE|Liczba miesięcy na zwrot nadpłaty po złożeniu zeznania
pcc_umowa_spolki_stawka|pcc.umowa_spolki_stawka|ULAMEK|Stawka PCC od umowy spółki
pcc_ruchomosci_stawka|pcc.ruchomosci_stawka|ULAMEK|Stawka PCC od sprzedaży rzeczy ruchomych
pcc_ruchomosci_prog_zwolnienia|pcc.ruchomosci_prog_zwolnienia|ZL|Kwota zwolnienia PCC od sprzedaży rzeczy ruchomych
pcc_pozyczka_stawka|pcc.pozyczka_stawka|ULAMEK|Stawka PCC od umowy pożyczki
pcc_pozyczka_prog_zwolnienia|pcc.pozyczka_prog_zwolnienia|ZL|Kwota zwolnienia PCC od pożyczki
dywidenda_pit_stawka|pit.dywidenda_stawka|ULAMEK|Stawka podatku od dywidendy
cit_est_stawka_maly|cit.est_stawka_maly|ULAMEK|Stawka ryczałtu estońskiego, podmiot mały
cit_est_stawka_pozostaly|cit.est_stawka_pozostaly|ULAMEK|Stawka ryczałtu estońskiego, pozostały podmiot
pit_est_pomniejszenie_maly|pit.est_pomniejszenie_maly|ULAMEK|Udział pomniejszający PIT wspólnika, podmiot mały
pit_est_pomniejszenie_pozostaly|pit.est_pomniejszenie_pozostaly|ULAMEK|Udział pomniejszający PIT wspólnika, pozostały podmiot
odsetki_pozyczka_pit_stawka|pit.odsetki_pozyczka_stawka|ULAMEK|Stawka podatku od odsetek od pożyczki
art29_ryczalt_nierezydent_stawka|pit.art29_ryczalt_nierezydent_stawka|ULAMEK|Stawka ryczałtu od zlecenia i dzieła nierezydenta
pit_wynagrodzenie_platnika_stawka|pit.wynagrodzenie_platnika_stawka|ULAMEK|Stawka zryczałtowanego wynagrodzenia płatnika
odsetki_za_zwloke_stawka|ordynacja.odsetki_za_zwloke_stawka|ULAMEK|Stawka odsetek za zwłokę od zaległości podatkowych
oplata_za_polecenie|ordynacja.oplata_za_polecenie|ZL|Opłata operatora za traktowanie przesyłki jako poleconej
zawieszenie_minimalny_okres_dni|ordynacja.zawieszenie_minimalny_okres_dni|DNI|Najkrótszy okres zawieszenia działalności
zawieszenie_krs_maks_miesiecy|ordynacja.zawieszenie_krs_maks_miesiecy|MIESIACE|Najdłuższy okres zawieszenia spółki wpisanej do KRS
zus_student_wiek_do_lat|zus.student_wiek_do_lat|LATA|Wiek, do którego uczeń albo student podlega ubezpieczeniom
wnip_okres_licencja_program|pit.wnip_okres_licencja_program|MIESIACE|Najkrótszy okres amortyzacji licencji na program komputerowy
wnip_okres_licencja_film_emisja|pit.wnip_okres_licencja_film_emisja|MIESIACE|Najkrótszy okres amortyzacji licencji na film albo emisję
wnip_okres_prace_rozwojowe|pit.wnip_okres_prace_rozwojowe|MIESIACE|Najkrótszy okres amortyzacji zakończonych prac rozwojowych
wnip_okres_pozostale|pit.wnip_okres_pozostale|MIESIACE|Najkrótszy okres amortyzacji pozostałych wartości niematerialnych
zasilek_chorobowy_stopa|place.zasilek_chorobowy_stopa|ULAMEK|Stopa zasiłku chorobowego
zasilek_chorobowy_stopa_100|place.zasilek_chorobowy_stopa_100|ULAMEK|Stopa zasiłku chorobowego w przypadkach stu procent
zasilek_dni_miesiaca_zasilkowego|place.dni_miesiaca_zasilkowego|DNI|Liczba dni miesiąca zasiłkowego
zasilek_miesiecy_podstawy|place.zasilek_miesiecy_podstawy|MIESIACE|Liczba miesięcy podstawy wymiaru zasiłku
zasilek_odliczenie_od_przychodu|place.zasilek_odliczenie_od_przychodu|ULAMEK|Odliczenie od przychodu niepracownika przy zasiłku
zasilek_prog_liczby_ubezpieczonych|place.zasilek_prog_liczby_ubezpieczonych|SZTUKI|Liczba ubezpieczonych od której płatnik wypłaca zasiłek
zasilek_wypadkowy_stopa|place.zasilek_wypadkowy_stopa|ULAMEK|Stopa zasiłku wypadkowego
zasilek_wynagrodzenie_platnika_stopa|place.wynagrodzenie_platnika_stopa|ULAMEK|Stopa wynagrodzenia płatnika za wypłatę świadczeń
zasilek_macierzynski_stopa_100|place.zasilek_macierzynski_stopa_100|ULAMEK|Stopa zasiłku macierzyńskiego, sto procent
zasilek_macierzynski_stopa_rodzicielski|place.zasilek_macierzynski_stopa_rodzicielski|ULAMEK|Stopa zasiłku macierzyńskiego za urlop rodzicielski
zasilek_macierzynski_stopa_art_30a|place.zasilek_macierzynski_stopa_art_30a|ULAMEK|Stopa zasiłku macierzyńskiego przy wniosku z art. 30a
fep_stawka|place.fep_stawka|ULAMEK|Stawka składki na Fundusz Emerytur Pomostowych
zasilek_opiekunczy_stopa|place.zasilek_opiekunczy_stopa|ULAMEK|Stopa zasiłku opiekuńczego
zasilek_opieka_limit_grupa_a|place.zasilek_opieka_limit_grupa_a|DNI|Limit dni opieki nad dzieckiem, grupa A
zasilek_opieka_limit_grupa_b|place.zasilek_opieka_limit_grupa_b|DNI|Limit dni opieki nad dzieckiem, grupa B
zasilek_opieka_limit_grupa_c|place.zasilek_opieka_limit_grupa_c|DNI|Limit dni opieki nad dzieckiem, grupa C
zasilek_opieka_limit_laczny|place.zasilek_opieka_limit_laczny|DNI|Łączny limit dni opieki w roku
zasilek_opieka_limit_bez_grupy_a|place.zasilek_opieka_limit_bez_grupy_a|DNI|Limit dni opieki bez grupy A
zasilek_opieka_chore_dziecko_wiek_lat|place.zasilek_opieka_chore_dziecko_wiek_lat|LATA|Wiek chorego dziecka uprawniający do opieki
ekwiwalent_dzielnik_wspolczynnika|place.ekwiwalent_dzielnik|SZTUKI|Dzielnik współczynnika ekwiwalentu za urlop
ppk_cykl_rezygnacji_lat|place.ppk_cykl_rezygnacji_lat|LATA|Długość cyklu do rezygnacji z PPK
ppk_rok_poczatku_cyklu|place.ppk_rok_poczatku_cyklu|SZTUKI|Rok początku cyklu PPK
student_wiek_do_ukonczenia|place.student_wiek_do_ukonczenia|LATA|Wiek, do którego student podlega ubezpieczeniom
wypadkowa_prog_iwa_ubezpieczonych|place.wypadkowa_prog_ubezpieczonych|SZTUKI|Liczba ubezpieczonych od której ZUS ustala stopę wypadkową
zus_udzial_wypadkowej_do_dziewieciu|rdzen.wypadkowa_udzial_malego_platnika|ULAMEK|Udział najwyższej stopy wypadkowej dla płatnika do dziewięciu ubezpieczonych
pfron_stawka_wplaty|place.pfron_stawka_wplaty|ULAMEK|Stawka wpłaty na PFRON
pfron_prog_zatrudnienia|place.pfron_prog_zatrudnienia|SZTUKI|Próg zatrudnienia osób z niepełnosprawnościami
pfron_wskaznik_zatrudnienia|place.pfron_wskaznik_zatrudnienia|ULAMEK|Wskaźnik zatrudnienia osób z niepełnosprawnościami
przecietne_kwartalne_pfron|place.przecietne_kwartalne_pfron|ZL|Przeciętne wynagrodzenie kwartalne dla PFRON
zfss_prog_etatow|place.zfss_prog_etatow|SZTUKI|Próg etatów uprawniający do ZFŚS
zfss_procent_odpisu|place.zfss_procent_odpisu|ULAMEK|Procent odpisu na ZFŚS
zfss_procent_pierwszej_raty|place.zfss_procent_pierwszej_raty|ULAMEK|Procent pierwszej raty pożyczki z ZFŚS
zfss_przecietne_rok|place.zfss_przecietne_rok|ZL|Przeciętne wynagrodzenie w roku dla ZFŚS
zfss_przecietne_ii_polrocze|place.zfss_przecietne_ii_polrocze|ZL|Przeciętne wynagrodzenie w drugim półroczu dla ZFŚS
"""

# Terminy: stary klucz, nowy klucz, typ (dzien: dzień miesiąca następnego, dni: po dniach,
# dni_roboczych: po dniach roboczych), przesunięcie, nazwa.
TERMINY = """
dra_dzien_pozostali|zus.dra_dzien_pozostali|dzien|NASTEPNY_ROBOCZY|Termin DRA dla pozostałych płatników
dra_dzien_osoby_prawnej|zus.dra_dzien_osoby_prawnej|dzien|NASTEPNY_ROBOCZY|Termin DRA dla osób prawnych
zaliczka_pit_dzien|pit.zaliczka_dzien|dzien|NASTEPNY_ROBOCZY|Termin zaliczki PIT
pit4_dzien_zaliczki|pit.pit4_dzien_zaliczki|dzien|NASTEPNY_ROBOCZY|Termin wpłaty zaliczek płatnika na PIT-4
zaliczka_cit_dzien|cit.zaliczka_dzien|dzien|NASTEPNY_ROBOCZY|Termin zaliczki CIT
jpk_vat_dzien|vat.jpk_dzien|dzien|NASTEPNY_ROBOCZY|Termin złożenia JPK_VAT
jpk_v7k_ewidencja_dzien|vat.jpk_v7k_ewidencja_dzien|dzien|NASTEPNY_ROBOCZY|Termin złożenia JPK_V7K z ewidencji
jpk_v7k_kwartal_dzien|vat.jpk_v7k_kwartal_dzien|dzien|NASTEPNY_ROBOCZY|Termin złożenia JPK_V7K kwartalnego
vat_ue_dzien|vat.ue_dzien|dzien|NASTEPNY_ROBOCZY|Termin składania informacji podsumowującej VAT-UE
zawiadomienie_kwartalne_vat_dzien|vat.zawiadomienie_kwartalne_dzien|dzien|NASTEPNY_ROBOCZY|Termin zawiadomienia o rozliczaniu kwartalnym
vat_dzien_deklaracji|vat.dzien_deklaracji|dzien|NASTEPNY_ROBOCZY|Termin składania deklaracji VAT
zapis_przychodu_kpir_dzien|kpir.zapis_przychodu_dzien|dzien|NASTEPNY_ROBOCZY|Termin zapisu przychodu w KPiR
wycena_spisu_dni|kpir.wycena_spisu_dni|dni|BRAK|Termin wyceny spisu z natury
pfron_dzien_wplaty|place.pfron_dzien_wplaty|dzien|NASTEPNY_ROBOCZY|Termin wpłaty na PFRON
ppk_wplaty_dzien|place.ppk_wplaty_dzien|dzien|NASTEPNY_ROBOCZY|Termin wpłaty PPK
wynagrodzenie_termin_wyplaty_dnia|place.wynagrodzenie_termin_wyplaty_dnia|dzien|POPRZEDNI_ROBOCZY|Termin wypłaty wynagrodzenia
korekta_119g_termin_dni|ordynacja.korekta_119g_termin_dni|dni|NASTEPNY_ROBOCZY|Termin korekty po zawiadomieniu z art. 200
vat_dni_ulgi_zle_dlugi|vat.ulga_zle_dlugi_dni|dni|BRAK|Liczba dni od terminu płatności dla ulgi na złe długi
vat_dni_kasowa_nabywca_nieczynny|vat.kasowa_nabywca_nieczynny_dni|dni|BRAK|Liczba dni dla kasowego rozliczenia z nabywcą nieczynnym
vat_dni_faktury_budowlanej|vat.faktura_budowlana_dni|dni|NASTEPNY_ROBOCZY|Liczba dni od wykonania usługi budowlanej na fakturze
vat_rachunek_termin_postanowienia_dni|vat.rachunek_termin_postanowienia_dni|dni|NASTEPNY_ROBOCZY|Termin wydania postanowienia przy rachunku
sme_dni_informacji_po_przekroczeniu|vat.sme_dni_informacji_po_przekroczeniu|dni_roboczych|BRAK|Termin informacji po przekroczeniu limitu SME
biala_lista_dni_zaw_nr|bank.biala_lista_dni_zaw_nr|dni|NASTEPNY_ROBOCZY|Termin zgłoszenia ZAW-NR po zleceniu przelewu
zmiana_danych_ceidg_termin_dni|ordynacja.zmiana_danych_ceidg_dni|dni|BRAK|Termin zgłoszenia zmiany danych w CEIDG
crbr_termin_dni_roboczych|bank.crbr_termin_dni_roboczych|dni_roboczych|BRAK|Termin zgłoszenia do rejestru beneficjentów
pcc_zgloszenie_termin_dni|pcc.zgloszenie_termin_dni|dni|NASTEPNY_ROBOCZY|Termin zgłoszenia czynności PCC
cit_zle_dlugi_dni|cit.zle_dlugi_dni|dni|BRAK|Liczba dni od terminu płatności dla złych długów CIT
zaplata_dni_od_doreczenia|ordynacja.zaplata_dni_od_doreczenia|dni|NASTEPNY_ROBOCZY|Termin płatności od doręczenia decyzji
zasilek_termin_wniosku_30a_dni|place.zasilek_termin_wniosku_30a_dni|dni|BRAK|Termin wniosku o zasiłek po porodzie
"""

# Okresy obowiązywania: wartości 1 i 0. Zapisuje się tylko okna z wartością 1.
OKRESY = """
jpk_st_pit_zwolnienie|pit.jpk_st_zwolnienie|Zwolnienie z obowiązku JPK_ST dla PIT
ksiegi_st_cit_zwolnienie|ksiegi.st_cit_zwolnienie|Zwolnienie z obowiązku sprawozdania finansowego dla CIT
vat_mpp_numer_ksef_w_komunikacie|vat.mpp_numer_ksef_w_komunikacie|Obowiązek podania numeru KSeF w komunikacie MPP
biala_lista_zaplata_spoza_wykazu_wyklucza_koszt|bank.zaplata_spoza_wykazu_wyklucza_koszt|Zapłata spoza białej listy wyklucza koszt, PIT i CIT
mpp_zaplata_poza_mpp_wyklucza_koszt|vat.zaplata_poza_mpp_wyklucza_koszt|Zapłata poza MPP wyklucza koszt
zwrot_nadplaty_skladki_wniosek_rzs_r|zus.wniosek_rzs_r_zwrot_nadplaty|Termin wniosku RZS-R o zwrot nadpłaty składki zdrowotnej
"""

# Punkty ryczałtu: wiersze jednej tabeli, kod to numer punktu z art. 12 ust. 1.
PUNKTY = {
    "ryczalt_stawka_pkt_1": ("1", "Punkt 1, przychody ze sprzedaży i usług"),
    "ryczalt_stawka_pkt_1b": ("1b", "Punkt 1 lit. b, od 2027 r."),
    "ryczalt_stawka_pkt_2": ("2", "Punkt 2, przychody z wykonywania wolnych zawodów"),
    "ryczalt_stawka_pkt_2a": ("2a", "Punkt 2a, przychody z wybranych usług"),
    "ryczalt_stawka_pkt_2b": ("2b", "Punkt 2b, przychody z wybranych usług"),
    "ryczalt_stawka_pkt_3": ("3", "Punkt 3, przychody z wybranych usług"),
    "ryczalt_stawka_pkt_4_niska": ("4_niska", "Punkt 4, przychody do progu"),
    "ryczalt_stawka_pkt_4_wysoka": ("4_wysoka", "Punkt 4, nadwyżka ponad próg"),
    "ryczalt_stawka_pkt_4_powiazany": ("4_powiazany", "Punkt 4, nadwyżka od podmiotu powiązanego, od 2027 r."),
    "ryczalt_stawka_pkt_5": ("5", "Punkt 5, przychody z wybranych usług"),
    "ryczalt_stawka_pkt_6": ("6", "Punkt 6, przychody z wybranych usług"),
    "ryczalt_stawka_pkt_7": ("7", "Punkt 7, przychody z pozostałych źródeł"),
}

# Wykaz stawek amortyzacyjnych jest tabelą kodów: kod to symbol KŚT, a stawka to jedyna kolumna.
WYKAZ_KOLUMNA = "stawka"


@dataclass(frozen=True, slots=True)
class Pozycja:
    """Nowy klucz starego wpisu: rodzaj wpisu, jednostka (fakt) albo typ i przesunięcie (termin)."""

    nowy: str
    nazwa: str
    jednostka: str = ""
    typ: str = ""
    przesuniecie: str = ""


@dataclass(frozen=True, slots=True)
class Tekst:
    """Przyjęty tekst aktu z katalogu tekstów aktu: ELI tekstu, rodzaj, stan prawny i plik względem tego katalogu."""

    eli_tekstu: str
    rodzaj: str
    stan_prawny: date
    plik: str
    uwzglednione: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Wersja:
    """Okno po przycięciu do dowodu. `rodzaj` to `przepis` albo `znany_od`, a `stary_*` to okno z rejestru."""

    od: date
    do: date | None
    rodzaj: str
    eli: str
    jednostka: str
    odczytano_z: str
    podstawy: tuple[tuple[str, str], ...]
    wartosc: Decimal
    stary_od: date
    stary_do: date | None


def _tablica(tekst: str) -> dict[str, tuple[str, ...]]:
    wynik: dict[str, tuple[str, ...]] = {}
    for linia in tekst.strip().splitlines():
        czesci = tuple(linia.split("|"))
        wynik[czesci[0]] = czesci[1:]
    return wynik


def _teksty_aktow(katalog: Path) -> dict[str, tuple[Tekst, ...]]:
    """Teksty z `meta.json` w katalogu tekstów aktu, od najstarszego stanu prawnego."""
    wynik: dict[str, list[Tekst]] = {}
    for meta in sorted((katalog / "akty").glob("*/*/meta.json")):
        dane = json.loads(meta.read_text(encoding="utf-8"))
        plik = meta.parent / "tekst.txt"
        if dane.get("stan_prawny") is None or not plik.is_file():
            continue
        tekst = Tekst(
            eli_tekstu=dane["eli_tekstu"],
            rodzaj=dane["rodzaj"],
            stan_prawny=date.fromisoformat(dane["stan_prawny"]),
            plik=plik.relative_to(katalog).as_posix(),
            uwzglednione=tuple(dane["uwzglednione"]),
        )
        wynik.setdefault(dane["eli"], []).append(tekst)
    return {eli: tuple(sorted(teksty, key=lambda t: t.stan_prawny)) for eli, teksty in wynik.items()}


def _akty_w_pliku() -> dict[str, object]:
    return tomllib.loads(AKTY_PLIK.read_text(encoding="utf-8"))


def _istniejace_klucze() -> frozenset[str]:
    klucze: set[str] = set()
    for plik in DANE.glob("*.toml"):
        dane = tomllib.loads(plik.read_text(encoding="utf-8"))
        for rodzaj in ("fakt", "okres", "tabela", "termin"):
            klucze.update(wpis["klucz"] for wpis in dane.get(rodzaj, []))
    return frozenset(klucze)


def _wersje(
    okna: list[stary.Regula],
    eli_aktow: frozenset[str],
    teksty: dict[str, tuple[Tekst, ...]],
) -> tuple[list[Wersja], list[str]]:
    """Przycina okna do dowodu. Zwraca wersje i powody, dla których okno nie weszło albo się skróciło.

    Dowodem jest ostatnia podstawa, której akt jest w `akty.toml`. Gdy akt ma tekst, a okno zaczyna się
    przed jego najstarszym stanem prawnym, wartość znamy od tego stanu (`znany_od`), a wcześniej odmowa.
    """
    wersje: list[Wersja] = []
    powody: list[str] = []
    for okno in sorted(okna, key=lambda o: o.obowiazuje_od):
        ps = tuple(
            (p.eli, p.jednostka)
            for p in okno.podstawy
            if p.eli in eli_aktow and JEDNOSTKA.fullmatch(p.jednostka) is not None
        )
        if not ps:
            zle = ", ".join(sorted({p.eli for p in okno.podstawy}))
            powody.append(f"od {okno.obowiazuje_od.isoformat()}: brak podstawy w akty.toml ({zle})")
            continue
        eli, jednostka = ps[-1]
        tekst = teksty.get(eli, ())
        od = okno.obowiazuje_od
        if not tekst:
            if od == date.min:
                powody.append(f"{eli} {jednostka}: początek nieznany, akt bez tekstu w akty/")
                continue
            wersje.append(Wersja(od, okno.obowiazuje_do, "przepis", eli, jednostka, "", ps, okno.wartosc, od, okno.obowiazuje_do))
            continue
        najstarszy = tekst[0]
        if od >= najstarszy.stan_prawny:
            wersje.append(Wersja(od, okno.obowiazuje_do, "przepis", eli, jednostka, "", ps, okno.wartosc, od, okno.obowiazuje_do))
            continue
        if okno.obowiazuje_do is not None and okno.obowiazuje_do < najstarszy.stan_prawny:
            powody.append(
                f"{eli} {jednostka}: okno do {okno.obowiazuje_do.isoformat()} sprzed najstarszego tekstu "
                f"{najstarszy.eli_tekstu} (stan {najstarszy.stan_prawny.isoformat()}), wartość nieznana"
            )
            continue
        powody.append(
            f"{eli} {jednostka}: od {od.isoformat()} sprzed najstarszego tekstu {najstarszy.eli_tekstu}, "
            f"wartość znana od stanu {najstarszy.stan_prawny.isoformat()}"
        )
        wersje.append(
            Wersja(najstarszy.stan_prawny, okno.obowiazuje_do, "znany_od", eli, jednostka, najstarszy.eli_tekstu, ps, okno.wartosc, od, okno.obowiazuje_do)
        )
    return wersje, powody


def _str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def _podstawy_toml(ps: tuple[tuple[str, str], ...]) -> str:
    return "[" + ", ".join(f"{{ eli = {_str(e)}, jednostka = {_str(j)} }}" for e, j in ps) + "]"


def _dowod_toml(w: Wersja) -> list[str]:
    if w.rodzaj == "przepis":
        return ['od_rodzaj = "przepis"', f"od_podstawa = {{ eli = {_str(w.eli)}, jednostka = {_str(w.jednostka)} }}"]
    return ['od_rodzaj = "znany_od"', f"odczytano_z = {_str(w.odczytano_z)}"]


def _komentarz(w: Wersja) -> str:
    koniec = w.stary_do.isoformat() if w.stary_do else "bez końca"
    return f"# Stary rejestr: od {w.stary_od.isoformat()} do {koniec}."


def _koniec(w: Wersja, koniec_bez_kresu: str) -> list[str]:
    if w.do is None:
        return []
    return [f"do = {w.do.isoformat()}", f'koniec = "{koniec_bez_kresu}"']


def _blok_fakt(p: Pozycja, czytaj_na: str, wersje: list[Wersja], gdzie: str) -> list[str]:
    linie = [
        "[[fakt]]",
        f"klucz = {_str(p.nowy)}",
        f"nazwa = {_str(p.nazwa)}",
        f"jednostka = {_str(p.jednostka)}",
        f"czytaj_na = {_str(czytaj_na)}",
        'odnawiane = "nie"',
        f"gdzie_szukac = {_str(gdzie)}",
    ]
    for w in wersje:
        linie += ["", _komentarz(w), "[[fakt.wersja]]", f"od = {w.od.isoformat()}"]
        linie += _koniec(w, "nastepna_wartosc") + _dowod_toml(w)
        linie += [f"wartosc = {_str(format(w.wartosc, 'f'))}", f"podstawy = {_podstawy_toml(w.podstawy)}"]
    return linie


def _blok_okres(p: Pozycja, wersje: list[Wersja], gdzie: str) -> list[str]:
    linie = ["[[okres]]", f"klucz = {_str(p.nowy)}", f"nazwa = {_str(p.nazwa)}", f"gdzie_szukac = {_str(gdzie)}"]
    for w in wersje:
        linie += ["", _komentarz(w), "[[okres.wersja]]", f"od = {w.od.isoformat()}"]
        linie += _koniec(w, "uchylony") + _dowod_toml(w)
        linie += [f"podstawy = {_podstawy_toml(w.podstawy)}"]
    return linie


def _wzor(typ: str, liczba: int) -> str:
    """Wzór terminu z typu z tabeli `TERMINY`. `dzien` to dzień miesiąca następnego po zdarzeniu. Przesunięcie
    bierze się z tabeli, a nie z typu."""
    if typ == "dzien":
        return f'{{ typ = "dzien_miesiaca", miesiecy_po = 1, dzien = {liczba} }}'
    if typ == "dni_roboczych":
        return f'{{ typ = "po_dniach_roboczych", liczba = {liczba} }}'
    return f'{{ typ = "po_dniach", liczba = {liczba} }}'


def _blok_termin(p: Pozycja, wersje: list[Wersja], gdzie: str) -> list[str]:
    linie = ["[[termin]]", f"klucz = {_str(p.nowy)}", f"nazwa = {_str(p.nazwa)}", f"gdzie_szukac = {_str(gdzie)}"]
    for w in wersje:
        wzor = _wzor(p.typ, int(w.wartosc))
        przesuniecie = p.przesuniecie
        ps = w.podstawy
        if przesuniecie == "NASTEPNY_ROBOCZY":
            # Przesunięcie na następny dzień roboczy stoi na podstawie z art. 12 § 5 Ordynacji.
            ps = ps + (("DU/1997/926", "art. 12 § 5"),)
        linie += ["", _komentarz(w), "[[termin.wersja]]", f"od = {w.od.isoformat()}"]
        linie += _koniec(w, "nastepna_wartosc") + _dowod_toml(w)
        linie += [f"wzor = {wzor}", f"przesuniecie = {_str(przesuniecie)}", f"podstawy = {_podstawy_toml(ps)}"]
    return linie


@dataclass(frozen=True, slots=True)
class Wiersz:
    """Wiersz tabeli kodów: kod, nazwa, wartość kolumny i dodatkowe pola zapisane jako tekst TOML."""

    kod: str
    nazwa: str
    wartosc: str
    dodatki: str = ""


def _przedzialy(wiersze: dict[str, tuple[str, list[Wersja], str]]) -> list[tuple[Wersja, list[Wiersz]]]:
    """Dzieli okna wierszy na wersje tabeli: granica w każdym początku i tuż po każdym końcu okna."""
    granice: set[date] = set()
    for _, wersje, _ in wiersze.values():
        for w in wersje:
            granice.add(w.od)
            if w.do is not None:
                granice.add(w.do + timedelta(days=1))
    punkty = sorted(granice)
    wynik: list[tuple[Wersja, list[Wiersz]]] = []
    for i, start in enumerate(punkty):
        aktywne: list[tuple[str, str, Wersja, str]] = []
        for kod, (nazwa, wersje, dodatki) in wiersze.items():
            for w in wersje:
                if w.od <= start and (w.do is None or w.do >= start):
                    aktywne.append((kod, nazwa, w, dodatki))
        if not aktywne:
            continue
        if i + 1 < len(punkty):
            do: date | None = punkty[i + 1] - timedelta(days=1)
        elif any(w.do is None for _, _, w, _ in aktywne):
            do = None
        else:
            do = max(w.do for _, _, w, _ in aktywne if w.do is not None)
        wiodaca = max((w for _, _, w, _ in aktywne), key=lambda w: w.od)
        podstawy: list[tuple[str, str]] = []
        for _, _, w, _ in aktywne:
            for ps in w.podstawy:
                if ps not in podstawy:
                    podstawy.append(ps)
        if wiodaca.od == start:
            wersja = Wersja(start, do, wiodaca.rodzaj, wiodaca.eli, wiodaca.jednostka, wiodaca.odczytano_z, tuple(podstawy), Decimal(0), start, do)
        else:
            # Początek wersji wyznacza koniec okna innego wiersza, więc dowodem jest podstawa tego wiersza.
            wersja = Wersja(start, do, "przepis", wiodaca.eli, wiodaca.jednostka, "", tuple(podstawy), Decimal(0), start, do)
        wynik.append((wersja, [Wiersz(kod, nazwa, format(w.wartosc, "f"), dodatki) for kod, nazwa, w, dodatki in aktywne]))
    return wynik


def _blok_tabela(klucz: str, nazwa: str, czytaj_na: str, gdzie: str, wersje: list[tuple[Wersja, list[Wiersz]]]) -> list[str]:
    linie = [
        "[[tabela]]",
        f"klucz = {_str(klucz)}",
        f"nazwa = {_str(nazwa)}",
        f'kolumny = {{ {WYKAZ_KOLUMNA} = "ULAMEK" }}',
        f"czytaj_na = {_str(czytaj_na)}",
        'odnawiane = "nie"',
        f"gdzie_szukac = {_str(gdzie)}",
    ]
    for w, wiersze in wersje:
        linie += ["", _komentarz(w), "[[tabela.wersja]]", f"od = {w.od.isoformat()}"]
        linie += _koniec(w, "nastepna_wartosc") + _dowod_toml(w)
        linie += [f"podstawy = {_podstawy_toml(w.podstawy)}", "wiersze = ["]
        for r in wiersze:
            dodatki = f", {r.dodatki}" if r.dodatki else ""
            linie.append(f"  {{ kod = {_str(r.kod)}, nazwa = {_str(r.nazwa)}, {WYKAZ_KOLUMNA} = {_str(r.wartosc)}{dodatki} }},")
        linie.append("]")
    return linie


def _dopisz(sciezka: Path, bloki: list[list[str]]) -> None:
    """Dopisuje bloki na końcu pliku i zachowuje jego zakończenia linii. Istniejącej treści nie rusza."""
    surowe = sciezka.read_bytes() if sciezka.exists() else b""
    zakonczenie = b"\r\n" if b"\r\n" in surowe else b"\n"
    if surowe and not surowe.endswith(b"\n"):
        surowe += zakonczenie
    tresc = "\n\n".join("\n".join(blok) for blok in bloki) + "\n"
    if zakonczenie == b"\r\n":
        tresc = tresc.replace("\n", "\r\n")
    if surowe:
        surowe += zakonczenie
    with sciezka.open("wb") as plik:
        plik.write(surowe + tresc.encode("utf-8"))


def _dodatki_wykazu(w: stary.WierszWykazu) -> str:
    # Symbol KŚT może wystąpić w kilku wierszach wykazu, więc kodem wiersza jest numer z wykazu.
    dodatki: list[str] = [f"symbol = {_str(w.symbol_kst)}"]
    if w.wezszy_niz_rodzaj:
        dodatki.append("wezszy_niz_rodzaj = true")
    if w.reszta:
        dodatki.append("reszta = true")
    if w.wyjatki:
        dodatki.append("wyjatki = [" + ", ".join(_str(x) for x in w.wyjatki) + "]")
    return ", ".join(dodatki)


def _wiersz_zestawienia(stary_klucz: str, nowy: str, kod: str, powody: list[str]) -> str:
    powod = "; ".join(powody).replace("\t", " ").replace("\n", " ")
    return f"{stary_klucz}\t{nowy}\t{kod}\t{powod}"


def _kod(nowy: str, wersje: list[Wersja], powody: list[str], istniejace: frozenset[str]) -> str:
    """Status klucza: `juz_w_dane`, `nieprzeniesiony`, `przeniesiony` albo `przeniesiony_z_roznica`."""
    if nowy in istniejace:
        return "juz_w_dane"
    if not wersje:
        return "nieprzeniesiony"
    return "przeniesiony_z_roznica" if powody else "przeniesiony"


def _blok_akt(eli: str, teksty: tuple[Tekst, ...], stan: date) -> list[str]:
    linie = ["[[akt]]", f"eli = {_str(eli)}"]
    if teksty:
        linie.append(f"sprawdzono = {stan.isoformat()}")
    for t in teksty:
        linie += [
            "[[akt.tekst]]",
            f"eli_tekstu = {_str(t.eli_tekstu)}",
            f"rodzaj = {_str(t.rodzaj)}",
            f"stan_prawny = {t.stan_prawny.isoformat()}",
            f"plik = {_str(t.plik)}",
            f"uwzglednione = [{', '.join(_str(x) for x in t.uwzglednione)}]",
        ]
    return linie


def main() -> int:
    if ZESTAWIENIE.exists():
        print(f"Zestawienie już istnieje: {ZESTAWIENIE}. Bieg jednorazowy, nic nie zapisano.", file=sys.stderr)
        return 1

    fakty = _tablica(FAKTY)
    terminy = _tablica(TERMINY)
    okresy = _tablica(OKRESY)
    stare = list(dict.fromkeys(g.klucz for g in stary.REGULY))
    mapowane = list(fakty) + list(terminy) + list(okresy) + list(PUNKTY)
    if len(mapowane) != len(set(mapowane)):
        raise SystemExit("klucz starego rejestru występuje w dwóch tabelach mapowania")
    brak = sorted(set(stare) - set(mapowane))
    obce = sorted(set(mapowane) - set(stare))
    if brak or obce:
        raise SystemExit(f"mapowanie nie zgadza się z rejestrem: brak={brak} obce={obce}")

    okna: dict[str, list[stary.Regula]] = {}
    for g in stary.REGULY:
        okna.setdefault(g.klucz, []).append(g)

    cytowane: set[str] = {p.eli for g in stary.REGULY for p in g.podstawy}
    cytowane |= {w.podstawa.eli for w in stary.WYKAZ_STAWEK_AMORTYZACYJNYCH}
    eli_aktow = frozenset(cytowane)
    katalog_aktow = os.environ.get(ZMIENNA_KATALOGU, "").strip()
    if not katalog_aktow:
        print(f"brak {ZMIENNA_KATALOGU}: ustaw katalog tekstów aktów", file=sys.stderr)
        return 2
    teksty = _teksty_aktow(Path(katalog_aktow))
    akty = _akty_w_pliku()
    akty_lista = akty.get("akt", [])
    if not isinstance(akty_lista, list):
        raise SystemExit(f"{AKTY_PLIK}: [[akt]] nie jest tablicą tabel")
    bazowe_w_pliku = {akt["eli"] for akt in akty_lista}
    stan = akty["stan_prawny"]
    if not isinstance(stan, date):
        raise SystemExit(f"{AKTY_PLIK}: stan_prawny nie jest datą")
    istniejace = _istniejace_klucze()

    bloki: dict[Path, list[list[str]]] = {}
    wiersze: list[tuple[str, str, str, list[str]]] = []
    punkty: dict[str, tuple[str, list[Wersja], str]] = {}

    def wpisz(plik: Path, blok: list[str]) -> None:
        bloki.setdefault(plik, []).append(blok)

    for klucz in stare:
        if klucz in PUNKTY:
            kod_wiersza, nazwa_wiersza = PUNKTY[klucz]
            wersje, powody = _wersje(okna[klucz], eli_aktow, teksty)
            if wersje:
                punkty[kod_wiersza] = (nazwa_wiersza, wersje, "")
            wiersze.append((klucz, f"{RYCZALT_TABELA}/{kod_wiersza}", _kod(RYCZALT_TABELA, wersje, powody, istniejace), powody))
            continue
        if klucz in fakty:
            nowy, jednostka, nazwa = fakty[klucz]
            wersje, powody = _wersje(okna[klucz], eli_aktow, teksty)
            wiersze.append((klucz, nowy, _kod(nowy, wersje, powody, istniejace), powody))
            if wersje and nowy not in istniejace:
                czytaj_na = "poczatek_roku_podatkowego" if okna[klucz][0].zakres == stary.ZAKRES_ROCZNY else "dzien_zdarzenia"
                wpisz(DANE / f"{nowy.split('.')[0]}.toml", _blok_fakt(Pozycja(nowy, nazwa, jednostka), czytaj_na, wersje, stary.GDZIE_SZUKAC[klucz]))
            continue
        if klucz in terminy:
            nowy, typ, przesuniecie, nazwa = terminy[klucz]
            wersje, powody = _wersje(okna[klucz], eli_aktow, teksty)
            wiersze.append((klucz, nowy, _kod(nowy, wersje, powody, istniejace), powody))
            if wersje and nowy not in istniejace:
                wpisz(DANE / f"{nowy.split('.')[0]}.toml", _blok_termin(Pozycja(nowy, nazwa, typ=typ, przesuniecie=przesuniecie), wersje, stary.GDZIE_SZUKAC[klucz]))
            continue
        nowy, nazwa = okresy[klucz]
        wersje, powody = _wersje([g for g in okna[klucz] if g.wartosc == 1], eli_aktow, teksty)
        wiersze.append((klucz, nowy, _kod(nowy, wersje, powody, istniejace), powody))
        if wersje and nowy not in istniejace:
            wpisz(DANE / f"{nowy.split('.')[0]}.toml", _blok_okres(Pozycja(nowy, nazwa), wersje, stary.GDZIE_SZUKAC[klucz]))

    if punkty and RYCZALT_TABELA not in istniejace:
        wpisz(
            DANE / "ryczalt.toml",
            _blok_tabela(
                RYCZALT_TABELA,
                "Stawki ryczałtu według punktów art. 12 ust. 1",
                "dzien_zdarzenia",
                stary.GDZIE_SZUKAC[next(k for k in PUNKTY if k in okna)],
                _przedzialy(punkty),
            ),
        )

    wykaz: dict[str, tuple[str, list[Wersja], str]] = {}
    for numer, w in enumerate(stary.WYKAZ_STAWEK_AMORTYZACYJNYCH, start=1):
        kod_wiersza = f"{numer:03d}"
        okno = stary.Regula(
            klucz=WYKAZ_STARY,
            wartosc=w.stawka,
            obowiazuje_od=WYKAZ_OD,
            obowiazuje_do=None,
            zrodlo="zał. 1 do ustawy o PIT",
            podstawy=(w.podstawa,),
        )
        wersje, powody = _wersje([okno], eli_aktow, teksty)
        if wersje:
            wykaz[kod_wiersza] = (w.nazwa, wersje, _dodatki_wykazu(w))
        wiersze.append((WYKAZ_STARY, f"{WYKAZ_TABELA}/{kod_wiersza}", _kod(WYKAZ_TABELA, wersje, powody, istniejace), powody))
    if wykaz and WYKAZ_TABELA not in istniejace:
        wpisz(
            DANE / "pit.toml",
            _blok_tabela(
                WYKAZ_TABELA,
                "Wykaz rocznych stawek amortyzacyjnych",
                "dzien_zdarzenia",
                "Wykaz stawek amortyzacyjnych, załącznik nr 1 do ustawy o PIT.",
                _przedzialy(wykaz),
            ),
        )

    nowe = [n.split("/")[0] for _, n, _, _ in wiersze if n]
    powtorki = sorted({n for n in nowe if nowe.count(n) > 1 and n not in (RYCZALT_TABELA, WYKAZ_TABELA)})
    if powtorki:
        raise SystemExit(f"nowy klucz z dwóch starych kluczy: {powtorki}")

    for plik, blok in bloki.items():
        _dopisz(plik, blok)

    do_dopisania = sorted(cytowane - bazowe_w_pliku)
    if do_dopisania:
        nagl = [
            "# Akty cytowane przez dane przeniesione z rejestru stawek . Tytuł i skrót nieuzupełnione,",
            "# akt bez tekstu w akty/ ma tylko eli, a jego początki pochodzą z rejestru, nie z tekstu.",
        ]
        bloki_akt = [nagl]
        for eli in do_dopisania:
            bloki_akt.append(_blok_akt(eli, teksty.get(eli, ()), stan))
        _dopisz(AKTY_PLIK, bloki_akt)

    ZESTAWIENIE.parent.mkdir(parents=True, exist_ok=True)
    linie = ["stary\tnowy\tkod\tpowod_roznicy"]
    for klucz, nowy, kod, powody in wiersze:
        linie.append(_wiersz_zestawienia(klucz, nowy, kod, powody))
    ZESTAWIENIE.write_text("\n".join(linie) + "\n", encoding="utf-8")

    licznik: dict[str, int] = {}
    for klucz, _, kod, _ in wiersze:
        if klucz != WYKAZ_STARY:
            licznik[kod] = licznik.get(kod, 0) + 1
    wykaz_wiersze = [kod for klucz, _, kod, _ in wiersze if klucz == WYKAZ_STARY]
    licznik_wykazu: dict[str, int] = {}
    for kod in wykaz_wiersze:
        licznik_wykazu[kod] = licznik_wykazu.get(kod, 0) + 1
    print(f"kluczy starego rejestru: {len(stare)}")
    for kod in ("przeniesiony", "przeniesiony_z_roznica", "juz_w_dane", "nieprzeniesiony"):
        print(f"  {kod}: {licznik.get(kod, 0)}")
    print(f"wierszy wykazu: {len(wykaz_wiersze)}, stan: {licznik_wykazu}")
    print(f"akty dopisane do akty.toml: {len(do_dopisania)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
