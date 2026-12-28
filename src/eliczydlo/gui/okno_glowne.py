"""Główne okno — nawigacja po ekranach programu (patrz `_EKRANY` niżej
dla aktualnej listy — ten docstring celowo NIE powtarza liczby, żeby nie
stać się nieaktualnym zdaniem przy następnym ekranie), pasek
środowiska widoczny stale, routing wyników z
`watek_bazy.WatekBazy` do właściwego ekranu.

Wątek interfejsu (ten moduł) NIGDY nie dotyka bazy — każde pobranie
danych to `self._watek.wykonaj(id_polecenia, funkcja, ...)` (kolejka do
wątku roboczego), wynik wraca sygnałem `wynik_gotowy`/`blad`.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Sequence, cast

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from eliczydlo import __version__
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.bledy import OknoError
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import pokaz_blad_domenowy
from eliczydlo.gui.logowanie import znajdz_katalog_logow
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.pasek_srodowiska import OPIS_SRODOWISKA, SRODOWISKO_TEST, tytul_okna
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import pokaz_o_programie
from eliczydlo.gui.screens.bank import EkranBank
from eliczydlo.gui.screens.centrum_backup import EkranCentrumBackup
from eliczydlo.gui.screens.centrum_diagnostyka import EkranCentrumDiagnostyka
from eliczydlo.gui.screens.centrum_podmioty import EkranCentrumPodmioty
from eliczydlo.gui.screens.centrum_ustawienia_firmy import EkranCentrumUstawieniaFirmy
from eliczydlo.gui.screens.cit import EkranCit
from eliczydlo.gui.screens.estonski import EkranEstonski
from eliczydlo.gui.screens.jpk_kr_pd import EkranJpkKrPd
from eliczydlo.gui.screens.podatki_lokalne import EkranPodatkiLokalne
from eliczydlo.gui.screens.wspolnicy_spolki import EkranWspolnicySpolki
from eliczydlo.gui.screens.czynnosci_cywilnoprawne import EkranCzynnosciCywilnoprawne
from eliczydlo.gui.screens.deklaracje_place import EkranDeklaracjePlace
from eliczydlo.gui.screens.dra_rca_platnika import EkranDraRcaPlatnika
from eliczydlo.gui.screens.dokumenty import EkranDokumenty
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.screens.faktury_korekty import EkranFakturyKorekty
from eliczydlo.gui.screens.faktury_zaliczkowe import EkranFakturyZaliczkowej
from eliczydlo.gui.screens.historia import EkranHistoria
from eliczydlo.gui.screens.import_historii import EkranImportHistorii
from eliczydlo.gui.screens.kartoteka_placowa import EkranKartotekaPlacowa
from eliczydlo.gui.screens.kontrahenci import EkranKontrahenci
from eliczydlo.gui.screens.kontrola_miesiaca import EkranKontrolaMiesiaca
from eliczydlo.gui.screens.ile_odlozyc import EkranIleOdlozyc
from eliczydlo.gui.screens.ksiega import EkranKsiega
from eliczydlo.gui.screens.ksiegi_dziennik import EkranDziennik
from eliczydlo.gui.screens.ksiegi_obroty_salda import EkranObrotySalda
from eliczydlo.gui.screens.ksiegi_plan_kont import EkranPlanKont
from eliczydlo.gui.screens.ksiegi_polityka import EkranPolityka
from eliczydlo.gui.screens.lista_plac import EkranListaPlac
from eliczydlo.gui.screens.oss import EkranOss
from eliczydlo.gui.screens.pit11_danina import EkranPit11Danina
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.screens.korespondencja_urzedu import EkranKorespondencjiUrzedu
from eliczydlo.gui.screens.profile_podatkowe import EkranProfilePodatkowe
from eliczydlo.gui.screens.postepowania_podatkowe import EkranPostepowanPodatkowych
from eliczydlo.gui.screens.profile_ubezpieczeniowe import EkranProfileUbezpieczeniowe
from eliczydlo.gui.screens.platnosci_miesiaca import EkranPlatnosciMiesiaca
from eliczydlo.gui.screens.podsumowanie_miesiaca import EkranPodsumowanieMiesiaca
from eliczydlo.gui.screens.pulpit import KROKI as KROKI_PULPITU
from eliczydlo.gui.screens.pulpit import EkranPulpit
from eliczydlo.gui.screens.rachunki_bankowe import EkranRachunkiBankowe
from eliczydlo.gui.screens.prognoza_gotowki import EkranPrognozaGotowki
from eliczydlo.gui.screens.remanenty import EkranRemanenty
from eliczydlo.gui.screens.rozliczenie_roczne import EkranRozliczenieRoczne
from eliczydlo.gui.screens.ryczalt import EkranRyczalt
from eliczydlo.gui.screens.skrzynka import EkranSkrzynka
from eliczydlo.gui.screens.sprawozdanie import EkranSprawozdanie
from eliczydlo.gui.screens.srodki_trwale import EkranSrodkiTrwale
from eliczydlo.gui.screens.ustawienia import EkranUstawienia
from eliczydlo.gui.screens.vat_jpk import EkranVatJpk
from eliczydlo.gui.screens.sme import EkranSme
from eliczydlo.gui.screens.vat_ue import EkranVatUe
from eliczydlo.gui.screens.wyliczenia_miesiaca import EkranWyliczeniaMiesiaca
from eliczydlo.gui.screens.wysylki_miesiaca import EkranWysylkiMiesiaca
from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia
from eliczydlo.gui.screens.zamkniecie_krok7 import EkranZamkniecieKrok7
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.stan_kopii import StanKopii, napis_pigulki
from eliczydlo.gui.szkielet import MenuGlowne, NaglowekProgramu, PasekPowrotu, PasekZakladek, PasStanu
from eliczydlo.podatki.momenty import czas_w_polsce
from eliczydlo.uslugi import nawigacja
from eliczydlo.uslugi import okres as uslugi_okres
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import WatekZdalny
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi.aktualizacje import WynikSprawdzenia
from eliczydlo.uslugi.backup import ZrzutLokalny

#: Rodzaje ksiąg, które program zna — te same dwa napisy, które oddaje
#: `Konfiguracja.rodzaj_ksiegi`. Pozycje menu zależne od księgi i formy liczy
#: `uslugi.nawigacja`; okno tylko buduje ekrany, które podmiot może pokazać.
KPIR = "kpir"
KSIEGI_HANDLOWE = "ksiegi_handlowe"

#: Klucz pozycji menu programu, która NIE prowadzi do ekranu: otwiera okno
#: „O programie”. Rozłączny z kluczami ekranów z `uslugi.nawigacja.MENU`.
_KLUCZ_O_PROGRAMIE = "o_programie"

#: Druga pozycja menu programu bez ekranu: sprawdzenie GitHub Releases o nową wersję.
_KLUCZ_AKTUALIZACJA = "sprawdz_aktualizacje"

#: Id poleceń wysyłanych do `WatekBazy` — routing wyniku w
#: `_wynik_gotowy`/`_blad`.
_POL_PULPIT = "pulpit"
_POL_MENU = "menu_podmiotu"
_POL_KSIEGA = "ksiega"
_POL_EKSPORT = "eksport_ksiega"
_POL_PRZYCHOD = "przychod_ksiega"
_POL_WYDRUK = "ksiega_wydruk"
_POL_EKSPORT_ZAMKNIEC = "ksiega_eksport_zamkniec"
_POL_NATURA = "ksiega_natura"
_POL_KOREKTA_VAT = "ksiega_korekta_vat"
_POL_AKTUALIZACJA = "aktualizacja_sprawdz"
_POL_AKTUALIZACJA_KOPIA = "aktualizacja_kopia"
#: Sprawdzenie przy starcie (`[aktualizacja] sprawdzaj_przy_starcie`) ma
#: własne id, bo jego skutek na ekranie jest inny niż ręcznego: pasek
#: statusu zamiast okna komunikatu.
_POL_AKTUALIZACJA_START = "aktualizacja_przy_starcie"


#: Opis środowiska testowego na pasie stanu.
_TEKST_PROBNY = OPIS_SRODOWISKA[SRODOWISKO_TEST]


class OknoGlowne(QMainWindow):
    #: (entity_id) — właściciel wybrał w nagłówku INNY podmiot niż
    #: otwarty. Okno samo bazy nie przełącza: wymiana kontekstu (config,
    #: wątek, stan, okno) należy do `gui.przelaczanie.PrzelacznikPodmiotu`,
    #: bo okno nie może przeżyć własnej wymiany. Emitowane PO podbiciu
    #: rewizji powłoki, więc odpowiedzi zlecone dla poprzedniej firmy są
    #: już wtedy unieważnione.
    zadano_przelaczenie_podmiotu = Signal(str)
    #: (cel, komunikat) — ekran zapisał `config.toml` i prosi o przeładowanie: okno wczyta config od nowa,
    #: zbuduje się na nim od zera i pokaże ekran `cel` z komunikatem. Podpina to `gui.przelaczanie.PrzelacznikPodmiotu`.
    zadano_przeladowanie_configu = Signal(str, str)

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        parent=None,
        *,
        podmioty: Sequence[tuple[str, str]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._stan = stan

        self._nazwa_firmy = cfg.dane_surowe.get("firma", {}).get("nazwa", "Księgowość")
        self.setWindowTitle(tytul_okna(self._nazwa_firmy, stan.ksef_srodowisko))
        self.resize(1100, 700)

        # Powłoka — kontekst budowany TUTAJ, a nie przyjmowany
        # argumentem, bo sygnatura `OknoGlowne(cfg, watek, stan)` jest
        # używana przez `zrzuty_gui.py` i cztery pliki testów.
        self.kontekst_powloki = KontekstPowloki(cfg.firma_nip, self)
        self._okres = uslugi_okres.miesiac_startowy(cfg, date.today())
        self._okres_startowy = self._okres
        self._do_odswiezenia: set[Any] = set()
        self._tekst_kopii = ""
        self._tekst_bledu = ""
        self._tekst_srodowiska = ""
        self._chwila_pulpitu: datetime | None = None
        self._stan_kopii: StanKopii | None = None
        self._naglowek = NaglowekProgramu(
            self._nazwa_firmy,
            # Lista podmiotów pochodzi z rejestru (`uslugi.rejestr_podmiotow`)
            # i wchodzi tu gotowa, bo okno nie ma prawa decydować, jakie
            # firmy istnieją — patrz `gui.przelaczanie.pozycje_podmiotow`,
            # które gwarantuje, że podmiot TEGO okna jest pierwszy.
            # `None` (test, `zrzuty_gui.py`) znaczy „wiadomo tylko o
            # firmie z otwartego config.toml" i daje listę jednoelementową
            # — to samo, co okno pokazywało przed.
            tuple(podmioty)
            if podmioty
            else ((cfg.firma_nip, f"NIP {cfg.firma_nip}"),),
            stan.ksef_srodowisko,
        )
        self._naglowek.firma_wybrana.connect(self._podmiot_wybrany_w_naglowku)
        self._naglowek.okres_zmieniony.connect(self._zmien_okres)
        self._naglowek.ustaw_okres(self._okres)
        self.kontekst_powloki.podmiot_zmieniony.connect(self._podmiot_zmieniony)
        self.kontekst_powloki.dane_zapisane.connect(self.odswiez_po_zapisie)

        self._pas_stanu = PasStanu()
        self._tekst_srodowiska = _TEKST_PROBNY if stan.ksef_srodowisko == "test" else ""
        self._odswiez_pas_stanu()
        self._pasek_powrotu = PasekPowrotu()
        self._pasek_powrotu.powrot.connect(self._zmien_okres)

        # Odświeżenie kopii w pasie stanu istnieje tylko przy kopii z serwera (`WatekZdalny`).
        self._pas_stanu.pokaz_odswiez(isinstance(watek, WatekZdalny))

        # Rodzaj księgi rozstrzyga, KTÓRE ekrany w ogóle powstają (
        # Odczytany raz i zapamiętany, bo pytany jest
        # w kilku miejscach konstruktora, a `Konfiguracja.rodzaj_ksiegi`
        # ODMAWIA dla configu bez `forma_prawna` — jedno miejsce odmowy
        # daje jeden komunikat zamiast kilku takich samych.
        self._rodzaj_ksiegi = cfg.rodzaj_ksiegi

        def _widoczny(klucz: str) -> bool:
            """Czy ekran `klucz` jest w menu tego podmiotu: tor jego zakładki decyduje, czy go budować."""
            return nawigacja.dostepny(nawigacja.tor_ekranu(klucz), cfg)
        forma_prawna = cfg.forma_prawna

        # Forma prawna do paska górnego (brama 6: „JDG i spółka pokazują
        # właściwą nawigację i formę prawną"). Ustawiana TUTAJ, a nie w
        # konstruktorze `NaglowekProgramu` kilkanaście linii wyżej,
        # świadomie: `cfg.forma_prawna` ODMAWIA dla configu bez tego pola,
        # a jedynym miejscem tej odmowy ma zostać `cfg.rodzaj_ksiegi`
        # linijkę wyżej — inaczej ten sam brak dawałby dwa różne
        # komunikaty, zależnie od tego, co zdążyło się zbudować pierwsze.
        self._naglowek.ustaw_forme_prawna(cfg.forma_prawna)

        self._stos_ekranow = QStackedWidget()
        self._ekran_pulpit = EkranPulpit()
        # `None` znaczy „tej formy prawnej ten ekran nie dotyczy" — nie
        # „jeszcze nie zbudowany". Kolejność budowania została DOKŁADNIE
        # ta sama, co przed część ekranów zleca pobranie już we
        # własnym konstruktorze, więc przestawienie ich zmieniałoby
        # kolejność zleceń w kolejce wątku roboczego.
        self._ekran_ksiega = EkranKsiega() if _widoczny("ksiega") else None
        # Eksport księgi zapisuje serwer (tryb zdalny): panel pobiera plik do katalogu podręcznego.
        self._panel_eksportu_ksiegi: PanelPlikowSerwera | None = None
        if self._ekran_ksiega is not None:
            self._panel_eksportu_ksiegi = PanelPlikowSerwera(
                watek, self._ekran_ksiega, nazwa_rodzaju="eksport księgi"
            )
            self._panel_eksportu_ksiegi.setObjectName("ksiega_eksport_serwera")
            self._ekran_ksiega.dodaj_do_paska(self._panel_eksportu_ksiegi)
        self._ekran_zamkniecia = EkranZamkniecia(cfg, watek, stan)
        self._ekran_dokumenty = EkranDokumenty(cfg, watek)
        self._ekran_bank = EkranBank(cfg, watek)
        self._ekran_kontrola_miesiaca = EkranKontrolaMiesiaca(cfg, watek)
        self._ekran_wyliczenia_miesiaca = EkranWyliczeniaMiesiaca(cfg, watek)
        self._ekran_wysylki_miesiaca = EkranWysylkiMiesiaca(cfg, watek, stan)
        self._ekran_platnosci_miesiaca = EkranPlatnosciMiesiaca(cfg, watek)
        self._ekran_podsumowanie_miesiaca = (
            EkranPodsumowanieMiesiaca(cfg, watek) if _widoczny("podsumowanie_miesiaca") else None
        )
        self._ekran_zamkniecie_krok7 = EkranZamkniecieKrok7(cfg, watek)
        self._ekran_remanenty = EkranRemanenty(cfg, watek) if _widoczny("remanenty") else None
        self._ekran_rozliczenie_roczne = (
            EkranRozliczenieRoczne(cfg, watek) if _widoczny("rozliczenie_roczne") else None
        )
        self._ekran_pit11_danina = EkranPit11Danina(cfg, watek) if _widoczny("pit11_danina") else None
        self._ekran_faktury = EkranFakturySprzedazy(cfg, watek, stan)
        self._ekran_faktury_zakupu = EkranFakturyZakupu(cfg, watek, stan)
        self._ekran_faktury_zaliczkowe = EkranFakturyZaliczkowej(cfg, watek, stan)
        self._ekran_faktury_korekty = EkranFakturyKorekty(cfg, watek, stan)
        self._ekran_kontrahenci = EkranKontrahenci(cfg, watek, stan)
        self._ekran_import_historii = EkranImportHistorii(cfg, watek)
        self._ekran_srodki_trwale = EkranSrodkiTrwale(cfg, watek)
        self._ekran_ile_odlozyc = EkranIleOdlozyc(cfg, watek)
        self._ekran_podatki = EkranPodatki(cfg, watek, stan) if _widoczny("podatki") else None
        self._ekran_ryczalt = EkranRyczalt(cfg, watek, stan) if _widoczny("ryczalt") else None
        self._ekran_rachunki_bankowe = EkranRachunkiBankowe(cfg, watek)
        self._ekran_prognoza_gotowki = EkranPrognozaGotowki(cfg, watek)
        self._ekran_profile_podatkowe = (
            EkranProfilePodatkowe(cfg, watek) if _widoczny("profile_podatkowe") else None
        )
        self._ekran_postepowania_podatkowe = EkranPostepowanPodatkowych(cfg, watek)
        self._ekran_korespondencja_urzedu = EkranKorespondencjiUrzedu(cfg, watek)
        self._ekran_profile_ubezpieczeniowe = (
            EkranProfileUbezpieczeniowe(cfg, watek) if _widoczny("profile_ubezpieczeniowe") else None
        )
        self._ekran_wspolnicy_spolki = (
            EkranWspolnicySpolki(cfg, watek) if _widoczny("wspolnicy_spolki") else None
        )
        self._ekran_kartoteka_placowa = EkranKartotekaPlacowa(cfg, watek)
        self._ekran_lista_plac = EkranListaPlac(cfg, watek)
        self._ekran_deklaracje_place = EkranDeklaracjePlace(cfg, watek)
        self._ekran_dra_rca_platnika = EkranDraRcaPlatnika(cfg, watek)
        self._ekran_vat_jpk = EkranVatJpk(cfg, watek, stan)
        self._ekran_vat_ue = EkranVatUe(cfg, watek)
        self._ekran_sme = EkranSme(cfg, watek)
        self._ekran_oss = EkranOss(cfg, watek)
        self._ekran_ustawienia = EkranUstawienia(cfg, watek, stan)
        self._ekran_centrum_podmioty = EkranCentrumPodmioty(cfg, watek)
        self._ekran_centrum_ustawienia_firmy = EkranCentrumUstawieniaFirmy(cfg, watek)
        self._ekran_centrum_ustawienia_firmy.przeladowanie_zadane.connect(self.zadano_przeladowanie_configu)
        self._ekran_centrum_backup = EkranCentrumBackup(cfg, watek)
        self._ekran_centrum_diagnostyka = EkranCentrumDiagnostyka(cfg, watek)
        self._ekran_skrzynka = EkranSkrzynka(cfg, watek)
        self._ekran_historia = EkranHistoria(cfg, watek)
        # Ekrany ksiąg handlowych. Budowane na KOŃCU, a nie w
        # grupie `Księgowość`, do której należą w nawigacji: nawigacja i
        # kolejność budowania to dwie różne rzeczy (patrz `_rozloz`), a
        # dopisanie ich tutaj zostawia kolejność zleceń podmiotu na KPiR
        # bit w bit taką, jaka była — czyli i jego kadry zrzutów też.
        self._ekran_plan_kont = EkranPlanKont(cfg, watek) if _widoczny("ksiegi_plan_kont") else None
        self._ekran_dziennik = EkranDziennik(cfg, watek) if _widoczny("ksiegi_dziennik") else None
        self._ekran_obroty_salda = (
            EkranObrotySalda(cfg, watek) if _widoczny("ksiegi_obroty_salda") else None
        )
        self._ekran_sprawozdanie = (
            EkranSprawozdanie(cfg, watek) if _widoczny("sprawozdanie") else None
        )
        self._ekran_polityka = (
            EkranPolityka(cfg, watek) if _widoczny("ksiegi_polityka") else None
        )
        self._ekran_cit = EkranCit(cfg, watek) if _widoczny("cit") else None
        self._ekran_estonski = EkranEstonski(cfg, watek) if _widoczny("estonski") else None
        self._ekran_jpk_kr_pd = EkranJpkKrPd(cfg, watek) if _widoczny("jpk_kr_pd") else None
        self._ekran_podatki_lokalne = EkranPodatkiLokalne(cfg, watek) if _widoczny("podatki_lokalne") else None
        self._ekran_czynnosci_cywilnoprawne = EkranCzynnosciCywilnoprawne(cfg, watek) if _widoczny("czynnosci_cywilnoprawne") else None

        # Klucz -> widget. Zastępuje dwudziestotrzygałęziowy łańcuch
        # `if nazwa == "..."`, który stał tu wcześniej: łańcuch dopasowywał
        # ekran po ETYKIECIE widocznej w nawigacji, więc zmiana napisu
        # („Rozliczenie — Dokumenty" -> „Dokumenty miesiąca", czyli
        # dokładnie to, co robi ta przebudowa) wywracała go asercją. Klucz
        # jest stały i niewidoczny, etykieta jest zmienna i widoczna — to
        # są dwie różne rzeczy i teraz mają dwa różne miejsca.
        #
        # Od wartością bywa `None` — ekran, którego ta forma prawna
        # nie ma. Słownik `ekrany` niżej takie wpisy odsiewa, więc klucz
        # NIEZBUDOWANEGO ekranu nie istnieje: nawigacja prowadząca do
        # niego wywraca budowę okna asercją, zamiast dawać pustą stronę.
        wszystkie: dict[str, QWidget | None] = {
            "pulpit": self._ekran_pulpit,
            "ksiega": self._ekran_ksiega,
            "zamkniecia": self._ekran_zamkniecia,
            "dokumenty": self._ekran_dokumenty,
            "bank": self._ekran_bank,
            "prognoza_gotowki": self._ekran_prognoza_gotowki,
            "kontrola_miesiaca": self._ekran_kontrola_miesiaca,
            "wyliczenia_miesiaca": self._ekran_wyliczenia_miesiaca,
            "wysylki_miesiaca": self._ekran_wysylki_miesiaca,
            "platnosci_miesiaca": self._ekran_platnosci_miesiaca,
            "podsumowanie_miesiaca": self._ekran_podsumowanie_miesiaca,
            "zamkniecie_krok7": self._ekran_zamkniecie_krok7,
            "remanenty": self._ekran_remanenty,
            "rozliczenie_roczne": self._ekran_rozliczenie_roczne,
            "pit11_danina": self._ekran_pit11_danina,
            "faktury_sprzedaz": self._ekran_faktury,
            "faktury_zakup": self._ekran_faktury_zakupu,
            "faktury_zaliczkowe": self._ekran_faktury_zaliczkowe,
            "faktury_korekty": self._ekran_faktury_korekty,
            "kontrahenci": self._ekran_kontrahenci,
            "import_historii": self._ekran_import_historii,
            "srodki_trwale": self._ekran_srodki_trwale,
            "podatki": self._ekran_podatki,
            "ryczalt": self._ekran_ryczalt,
            "ile_odlozyc": self._ekran_ile_odlozyc,
            "rachunki_bankowe": self._ekran_rachunki_bankowe,
            "profile_podatkowe": self._ekran_profile_podatkowe,
            "postepowania_podatkowe": self._ekran_postepowania_podatkowe,
            "profile_ubezpieczeniowe": self._ekran_profile_ubezpieczeniowe,
            "korespondencja_urzedu": self._ekran_korespondencja_urzedu,
            "kartoteka_placowa": self._ekran_kartoteka_placowa,
            "lista_plac": self._ekran_lista_plac,
            "deklaracje_place": self._ekran_deklaracje_place,
            "dra_rca_platnika": self._ekran_dra_rca_platnika,
            "vat_jpk": self._ekran_vat_jpk,
            "vat_ue": self._ekran_vat_ue,
            "sme": self._ekran_sme,
            "oss": self._ekran_oss,
            "ustawienia": self._ekran_ustawienia,
            "centrum_podmioty": self._ekran_centrum_podmioty,
            "centrum_ustawienia_firmy": self._ekran_centrum_ustawienia_firmy,
            "centrum_backup": self._ekran_centrum_backup,
            "centrum_diagnostyka": self._ekran_centrum_diagnostyka,
            "skrzynka": self._ekran_skrzynka,
            "historia": self._ekran_historia,
            "ksiegi_plan_kont": self._ekran_plan_kont,
            "ksiegi_dziennik": self._ekran_dziennik,
            "ksiegi_obroty_salda": self._ekran_obroty_salda,
            "sprawozdanie": self._ekran_sprawozdanie,
            "ksiegi_polityka": self._ekran_polityka,
            "cit": self._ekran_cit,
            "estonski": self._ekran_estonski,
            "jpk_kr_pd": self._ekran_jpk_kr_pd,
            "podatki_lokalne": self._ekran_podatki_lokalne,
            "wspolnicy_spolki": self._ekran_wspolnicy_spolki,
            "czynnosci_cywilnoprawne": self._ekran_czynnosci_cywilnoprawne,
        }
        ekrany: dict[str, QWidget] = {
            klucz: widget
            for klucz, widget in wszystkie.items()
            if widget is not None
        }

        #: Klucz ekranu -> numer strony w stosie. Pasek procesu na Pulpicie i
        #: cele Skrzynki prowadzą po KLUCZU ekranu (`uslugi.nawigacja`), a numer
        #: zna tylko stos.
        self._numer_ekranu: dict[str, int] = {}
        for klucz, widget in ekrany.items():
            self._numer_ekranu[klucz] = self._stos_ekranow.count()
            self._stos_ekranow.addWidget(widget)

        self._rozeslij_okres()

        # Ekran, który podmiot może pokazać, ma być zbudowany, a zbudowany ma być w menu tego podmiotu.
        ekrany_w_menu = {
            zakladka.ekran
            for pozycja in nawigacja.MENU
            for zakladka in pozycja.zakladki
            if nawigacja.dostepny(zakladka.tor, cfg)
        }
        bez_widgetu = sorted(ekrany_w_menu - set(ekrany))
        assert not bez_widgetu, (
            f"menu podmiotu na księgach {self._rodzaj_ksiegi!r} i formie {forma_prawna!r} prowadzi do "
            f"ekranów, których to okno nie zbudowało: {bez_widgetu} — porównaj tor zakładek w "
            "`uslugi.nawigacja.MENU` z warunkami budowy ekranów wyżej"
        )
        bez_pozycji = sorted(set(ekrany) - ekrany_w_menu)
        assert not bez_pozycji, (
            "okno zbudowało ekrany spoza menu podmiotu na księgach "
            f"{self._rodzaj_ksiegi!r}: {bez_pozycji} — nie da się do nich wejść"
        )
        # Siedem kroków paska procesu na Pulpicie to siedem TYCH SAMYCH
        # ekranów. Sprawdzone tutaj, przy budowie okna, a nie przy
        # kliknięciu: literówka w kluczu daje wtedy krok, który po prostu
        # nic nie robi, i nikt się o tym nie dowie.
        brakujace = [k for _, k, _, _ in KROKI_PULPITU if k not in self._numer_ekranu]
        assert not brakujace, (
            f"kroki procesu na Pulpicie prowadzą do nieistniejących ekranów: "
            f"{brakujace} — porównaj `screens.pulpit.KROKI` z `uslugi.nawigacja.MENU`"
        )
        # Cele Skrzynki pracy: etykieta z usług -> ekran dla formy podmiotu. Ekran spoza okna to błąd budowy,
        # a nie przycisk, który po kliknięciu nic nie robi.
        etykiety_celow = set(nawigacja.CELE) | set(nawigacja.CELE_KSIEGI_HANDLOWE) | set(nawigacja.CELE_SPOLKA_CYWILNA)
        cele_skrzynki: dict[str, str] = {}
        for etykieta in sorted(etykiety_celow):
            ekran_celu = nawigacja.ekran_celu(cfg, etykieta)
            if ekran_celu is not None:
                cele_skrzynki[etykieta] = ekran_celu
        self._cele_skrzynki = cele_skrzynki
        self._ekran_skrzynka.ustaw_cele_otwieralne(frozenset(cele_skrzynki))
        cele_bez_ekranu = sorted(ekran_celu for ekran_celu in cele_skrzynki.values() if ekran_celu not in self._numer_ekranu)
        assert not cele_bez_ekranu, (
            "Skrzynka pracy odsyła do nieistniejących ekranów: "
            f"{cele_bez_ekranu} (księgi: {self._rodzaj_ksiegi!r}) — porównaj "
            "`uslugi.nawigacja.CELE` z `uslugi.nawigacja.MENU`"
        )

        # Menu programu pod nazwą firmy: pozycje, które nie prowadzą do ekranu.
        self._naglowek.menu_firmy.ustaw_pozycje(
            ((_KLUCZ_O_PROGRAMIE, "O programie…"), (_KLUCZ_AKTUALIZACJA, "Sprawdź nową wersję…"))
        )
        self._naglowek.menu_firmy.pozycja_wybrana.connect(self._wybrano_w_menu_firmy)

        self._menu: tuple[nawigacja.PozycjaMenu, ...] = ()
        self._biezacy_ekran = ""
        self._nawigacja = MenuGlowne()
        self._nawigacja.pozycja_wybrana.connect(self._wybrano_pozycje)
        self._pasek_zakladek = PasekZakladek()
        self._pasek_zakladek.zakladka_wybrana.connect(self._pokaz_ekran)

        # `QHBoxLayout` zamiast `QSplitter`: menu ma STAŁĄ szerokość (`styl.SZEROKOSC_MENU`),
        # a nie krawędź do przeciągania. Splitter dawał się zwinąć do zera i zostawiał okno bez menu.
        srodek = QWidget()
        uklad_srodka = QHBoxLayout(srodek)
        uklad_srodka.setContentsMargins(0, 0, 0, 0)
        uklad_srodka.setSpacing(0)
        uklad_srodka.addWidget(self._nawigacja)
        strona = QWidget()
        uklad_strony = QVBoxLayout(strona)
        uklad_strony.setContentsMargins(0, 0, 0, 0)
        uklad_strony.setSpacing(0)
        uklad_strony.addWidget(self._pasek_zakladek)
        uklad_strony.addWidget(self._stos_ekranow, 1)
        uklad_srodka.addWidget(strona, 1)

        centralny = QWidget()
        uklad = QVBoxLayout(centralny)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.setSpacing(0)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._pas_stanu)
        uklad.addWidget(self._pasek_powrotu)
        uklad.addWidget(srodek, 1)
        self.setCentralWidget(centralny)
        self._pokaz_ekran("pulpit")


        self._ekran_pulpit.krok_wybrany.connect(self._pokaz_ekran)
        self._ekran_skrzynka.zadano_ekran.connect(self._pokaz_ekran_z_skrzynki)
        self._ekran_ustawienia.srodowisko_zmienione.connect(self._srodowisko_zmienione)
        if self._ekran_ksiega is not None:
            self._ekran_ksiega.przycisk_eksport.clicked.connect(self._eksportuj_ksiege)
            self._ekran_ksiega.natura_zadana.connect(self._ustaw_natura_ksiegi)
            self._ekran_ksiega.przychod_zadany.connect(self._zaksieguj_przychod)
            self._ekran_ksiega.przycisk_wydruk.clicked.connect(self._drukuj_ksiege)
            self._ekran_ksiega.przycisk_eksport_zamkniec.clicked.connect(self._eksportuj_zamkniecia)
            self._ekran_ksiega.korekta_vat_zadana.connect(self._korekta_vat_ksiegi)
            # Lustro linii dla `_ekran_pulpit` wyżej — ten sam sygnał, ten
            # sam odbiorca. CTA pustej księgi („Przejdź do pierwszego
            # kroku") emituje KLUCZ ekranu, a `_pokaz_ekran` przyjmuje go
            # bez pytania; nieznany klucz jest po prostu cichy. Bez tej
            # linii przycisk był no-opem: sygnał leciał donikąd.
            self._ekran_ksiega.krok_wybrany.connect(self._pokaz_ekran)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        if isinstance(self._watek, WatekZdalny):
            self._pokaz_stan_kopii(self._watek.aktualny_stan_kopii)
            self._watek.stan_kopii.connect(self._pokaz_stan_kopii)
            self._ekran_pulpit.ustaw_stan_kopii(self._watek.aktualny_stan_kopii)
            self._watek.stan_kopii.connect(self._ekran_pulpit.ustaw_stan_kopii)
            self._watek.kopia_odswiezona.connect(self._kopia_odswiezona)
            self._pas_stanu.odswiez_zadano.connect(self._watek.odswiez_kopie)
            # Wiek kopii przelicza się co minutę: „5 min temu” starzeje się bez żadnego zdarzenia.
            zdalny = self._watek
            self._zegar_kopii = QTimer(self)
            self._zegar_kopii.timeout.connect(lambda: self._pokaz_stan_kopii(zdalny.aktualny_stan_kopii))
            self._zegar_kopii.start(60_000)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_PULPIT, self._blad)
        router.zarejestruj(_POL_MENU, self._blad)
        router.zarejestruj(_POL_KSIEGA, self._blad)
        router.zarejestruj(_POL_EKSPORT, self._blad)
        router.zarejestruj(_POL_PRZYCHOD, self._blad)
        router.zarejestruj(_POL_WYDRUK, self._blad)
        router.zarejestruj(_POL_EKSPORT_ZAMKNIEC, self._blad)
        router.zarejestruj(_POL_NATURA, self._blad)
        router.zarejestruj(_POL_KOREKTA_VAT, self._blad)
        router.zarejestruj(_POL_AKTUALIZACJA, self._blad)
        router.zarejestruj(_POL_AKTUALIZACJA_KOPIA, self._blad)
        router.zarejestruj(_POL_AKTUALIZACJA_START, self._blad_sprawdzenia_startowego)
        # `OknoGlowne` żyje przez cały czas działania aplikacji — jest
        # naturalnym odbiorcą ostatniej instancji dla `id_polecenia` bez
        # zarejestrowanego właściciela (patrz `router_bledow.py`,
        # `gui/README.md`).
        router.ustaw_domyslnego(self._blad)
        # Menu pochodzi z wątku, nie z bazy okna: pierwszy odczyt wybiera ekran startowy.
        self._odswiez_menu()

        #: okno ma OSTATNIE słowo w sprawie tego,
        # czyją powłoką wątek stempluje koperty — stąd to wywołanie stoi
        # PO zbudowaniu wszystkich ekranów, a nie zaraz po zbudowaniu
        # powłoki wyżej.
        #
        # Zmierzone, wprost, bo wcześniejszy opis tego miejsca
        # był nieprawdziwy w obie strony. Wątek dostaje powłokę leniwie, z
        # `dialogi.PowlokaEkranu._zwiaz`, a ta ustawia `self._okno or
        # self._wlasny`. Kilka ekranów (`rachunki_bankowe`,
        # `profile_podatkowe`, `profile_ubezpieczeniowe`, `vat_jpk`) zleca
        # pobranie JUŻ WE WŁASNYM KONSTRUKTORZE — czyli zanim
        # `_stos_ekranow.addWidget` wpięło je pod okno. `znajdz_powloke`
        # zwraca wtedy `None`, więc wątek dostawał kontekst PRYWATNY
        # ekranu: kopię zbudowaną z `cfg.firma_nip`, której nagłówek nigdy
        # nie przełącza. Zlecenia własne okna (Pulpit, księga, eksport)
        # szły potem właśnie z tą kopią.
        #
        # Dopóki podmiot był jeden, dawało to ten sam NIP i nie było tego
        # widać — dokładnie ta sama niewidzialność, którą dawał fallback
        # z. Przy przełączniku podmiotu powłoka okna jest jedyną, która
        # o przełączeniu wie, więc to ona ma być w wątku.
        self._watek.ustaw_powloke(self.kontekst_powloki)

        self._odswiez_dane()

        # Sprawdzenie nowej wersji przy starcie: WYŁĄCZNIE, gdy użytkownik
        # włączył flagę (domyślnie okno w ogóle nie łączy się z siecią).
        # Właściwość
        # `aktualizacja_sprawdzaj_przy_starcie` odmawia dla wartości nie-bool,
        # więc zły klucz w configu wywraca start komunikatem o configu, a nie
        # cichym pominięciem sprawdzenia (program nie zgaduje).
        if cfg.aktualizacja_sprawdzaj_przy_starcie:
            self._sprawdz_aktualizacje(przy_starcie=True)

    # --- pobieranie danych (wątek roboczy) ---

    def _wejscie_na_ekran(self, ekran: Any) -> None:
        # Zwolnienie SME, korespondencja, kartoteka płacowa, Księga, Kontrahenci, Podsumowanie miesiąca i postępowania
        # czytają dane wprost z bazy. Zapis w innym ekranie (np. faktura SME) albo w innym kliencie (kopia z serwera)
        # zmienia ich listy, więc przy wejściu czytają je od nowa, a nie z chwili budowy okna. Umowy kartoteki idą też
        # do panelu ZUS na tym samym ekranie.
        if ekran in self._do_odswiezenia:
            # Oznaczony ekran czyta przy wejściu raz, przez `_doczytaj`; drugi odczyt niżej dublowałby zapytanie.
            self._doczytaj(ekran)
            return
        if ekran is self._ekran_sme:
            self._ekran_sme.odswiez()
        elif ekran is self._ekran_korespondencja_urzedu:
            self._ekran_korespondencja_urzedu.odswiez()
        elif ekran is self._ekran_kartoteka_placowa:
            self._ekran_kartoteka_placowa.odswiez()
        elif ekran is self._ekran_postepowania_podatkowe:
            self._ekran_postepowania_podatkowe.odswiez()
        elif ekran is self._ekran_kontrahenci:
            self._ekran_kontrahenci.odswiez()
        elif ekran is self._ekran_ksiega:
            self._czytaj_ksiege()
        elif self._ekran_podsumowanie_miesiaca is not None and ekran is self._ekran_podsumowanie_miesiaca:
            self._ekran_podsumowanie_miesiaca.odswiez()

    def _kopia_odswiezona(self) -> None:
        """Kopia z serwera zastąpiła dane tego samego podmiotu. Ekrany się nie czyścą; każdy, który ma co
        czytać z kopii, robi to przez `PowlokaEkranu` (`na_odswiezenie_kopii`). Sygnał idzie przed odczytem pulpitu."""
        self.kontekst_powloki.kopia_odswiezona.emit()
        self._odswiez_dane()

    def _czytaj_ksiege(self) -> None:
        """Odczyt wierszy KPiR dla Księgi. Wołany z odświeżenia danych i przy wejściu na ekran Księgi.
        Rok bierze się z nagłówka, tak jak reszta ekranów miesięcznych."""
        if self._ekran_ksiega is not None:
            self._zlec_ksiege(int(self._okres[:4]))

    def _odswiez_dane(self) -> None:
        rok = int(self._okres[:4])
        # Data danych dotyczy zestawu, którego okno już nie pokazuje po zmianie miesiąca.
        self._chwila_pulpitu = None
        for ekran in self._ekrany_miesieczne():
            self._do_odswiezenia.add(ekran)
        self._doczytaj(self._stos_ekranow.currentWidget())
        self._naglowek.status.pracuje(f"Wczytywanie danych za rok {rok}…")
        # `kontekst_powloki.wyslij` zamiast `watek.wykonaj` — zapamiętuje
        # rewizję, w której zlecenie powstało, żeby odpowiedź sprzed
        # przełączenia podmiotu nie wpadła do świeżo przełączonego ekranu
        # (patrz `gui/kontekst_powloki.py`).
        self.kontekst_powloki.wyslij(
            self._watek, _POL_PULPIT, polecenia.pobierz_dane_pulpitu, rok
        )
        # Odczyt KPiR zlecany wyłącznie wtedy, gdy jest ekran, który go
        # pokaże. Bez tego warunku okno spółki wołałoby `kpir.widok
        # .wiersze_roku` na bazie, która wprawdzie MA tabelę `kpir_wpis`
        # ale nie
        # ma prawa mieć w niej ani jednego wiersza; zlecenie kosztowałoby
        # turę kolejki, żeby nikomu niczego nie pokazać.
        self._czytaj_ksiege()
        self._ekran_zamkniecia.odswiez()
        # Rok remanentów bierze się z nagłówka, nie z zegara: ekran dostaje go przy każdym odświeżeniu.
        # To samo odświeżenie wczytuje sekcję zakończenia działalności, która czyta stan z configu i bazy. Bez niego
        # zostaje napis „Wczytywanie stanu…” i wyszarzone przyciski, aż właściciel naciśnie „Pokaż” (C120#3).
        if self._ekran_remanenty is not None:
            self._ekran_remanenty.ustaw_rok(rok)
            self._ekran_remanenty.odswiez()
        self._ekran_kontrahenci.odswiez()
        self._ekran_srodki_trwale.odswiez()
        if self._ekran_pit11_danina is not None:
            self._ekran_pit11_danina.odswiez()
        # Po zapisie w innym ekranie (faktura SME, kurs) i po pobraniu kopii z serwera te ekrany czytają dane od nowa.
        self._ekran_sme.odswiez()
        self._ekran_korespondencja_urzedu.odswiez()
        self._ekran_postepowania_podatkowe.odswiez()
        if self._ekran_podsumowanie_miesiaca is not None:
            self._ekran_podsumowanie_miesiaca.odswiez()
        if self._ekran_podatki is not None:
            self._ekran_podatki.odswiez()
        if self._ekran_ryczalt is not None:
            self._ekran_ryczalt.odswiez()
        if self._ekran_pit11_danina is not None:
            self._ekran_pit11_danina.odswiez()
        # Ekrany ksiąg handlowych — istnieją wyłącznie na spółce, więc na
        # KPiR nie kosztują ani jednego zlecenia. Osobne warunki, a
        # nie pętla po krotce: `odswiez` jest tu metodą NIEZWIĄZANYCH
        # klas, a ich wspólnym typem bazowym jest `QWidget`, który jej nie
        # ma — pętla przechodziłaby w runtime i czerwieniła mypy.
        # Ukryty ekran sprawozdania doczyta dane przy wejściu (`showEvent`), więc zmiana danych nie zleca odczytu,
        # którego nikt nie zobaczy, a odmowa nie pojawia się przed wejściem na ekran.
        if self._ekran_sprawozdanie is not None and self._ekran_sprawozdanie.isVisible():
            self._ekran_sprawozdanie.odswiez()
        if self._ekran_plan_kont is not None:
            self._ekran_plan_kont.odswiez()
        if self._ekran_dziennik is not None:
            self._ekran_dziennik.odswiez()
        if self._ekran_obroty_salda is not None:
            self._ekran_obroty_salda.odswiez()
        if self._ekran_polityka is not None:
            self._ekran_polityka.odswiez()
        self._ekran_centrum_podmioty.odswiez()
        self._ekran_centrum_ustawienia_firmy.odswiez()
        self._ekran_centrum_backup.odswiez()
        # Skrzynka pracy i Historia SĄ tu odświeżane — obie czytają
        # wyłącznie lokalną bazę i `config.toml`. `uslugi.skrzynka` woła
        # `harmonogram.ostrzezenie_dla_pulpitu`, czyli ten sam odczyt
        # dziennika, którym zasila się Pulpit, a NIE `zapytaj_schtasks` z
        # limitem 20 s — to jest dokładnie ta różnica, która wyklucza
        # stąd Diagnostykę (patrz komentarz niżej).
        self._ekran_skrzynka.odswiez()
        self._ekran_historia.odswiez()
        # `Centrum — Diagnostyka` CELOWO nie jest tu odświeżana:
        # `uslugi.diagnostyka.stan_systemu` domyślnie pyta Harmonogram
        # Windows (`pytaj_system=True`, timeout 20 s w `zapytaj_schtasks`,
        #: "ekran wchodzi się rzadko, stąd domyślne
        # True") — wołanie tego przy KAŻDYM starcie programu i KAŻDEJ
        # zmianie podmiotu zamroziłoby na 20 s jedyny wątek kolejki
        # (ten sam powód, dla którego `uslugi.harmonogram
        # .ostrzezenie_dla_pulpitu` na Pulpicie celowo systemu NIE pyta).
        # Ekran ładuje się na żądanie: przyciskiem "Uruchom pełny test"
        # albo "Odśwież" po wejściu na zakładkę.

    def _ustaw_natura_ksiegi(self, wpis_id: int, kwota: str) -> None:
        if self._ekran_ksiega is None:
            return
        self._naglowek.status.pracuje("Zapisywanie wynagrodzenia w naturze…")
        self.kontekst_powloki.wyslij(
            self._watek,
            _POL_NATURA,
            polecenia.ustaw_wynagrodzenie_natura,
            wpis_id=wpis_id,
            kwota=kwota,
        )

    def _korekta_vat_ksiegi(self, rok: int) -> None:
        if self._ekran_ksiega is None:
            return
        self._naglowek.status.pracuje("Zapisywanie korekty VAT po utracie zwolnienia…")
        self.kontekst_powloki.wyslij(
            self._watek,
            _POL_KOREKTA_VAT,
            polecenia.korekta_vat_po_utracie,
            rok=rok,
        )

    def _zaksieguj_przychod(self, dane: dict[str, Any]) -> None:
        # Przychód bez faktury wysyła tylko ekran KPiR z własnego dialogu. Warunek zostaje,
        # bo metoda jest publiczną powierzchnią okna dla testów.
        if self._ekran_ksiega is None:
            return
        self._naglowek.status.pracuje("Księgowanie przychodu…")
        # `opis` z dialogu idzie do koperty jako opis zlecenia (`wyslij`), a do polecenia jako `opis_wpisu`.
        przychod = dict(dane)
        opis = przychod.pop("opis")
        self.kontekst_powloki.wyslij(
            self._watek, _POL_PRZYCHOD, polecenia.zaksieguj_przychod, opis=opis, opis_wpisu=opis, **przychod
        )

    def _drukuj_ksiege(self) -> None:
        # Warunek jak przy eksporcie: metoda jest publiczną powierzchnią okna dla testów.
        if self._ekran_ksiega is None:
            return
        rok = int(self._okres[:4])
        self._naglowek.status.pracuje(f"Drukowanie księgi za rok {rok}…")
        self.kontekst_powloki.wyslij(
            self._watek, _POL_WYDRUK, polecenia.drukuj_ksiege, rok=rok, opis=f"Wydruk KPiR za rok {rok}"
        )

    def _pokaz_plik_ksiegi(self, sciezka: object) -> None:
        # Plik z serwera (tryb zdalny) pobiera panel eksportu księgi; lokalnie panel tylko wskazuje plik.
        if self._panel_eksportu_ksiegi is not None:
            self._panel_eksportu_ksiegi.ustaw_pliki([str(sciezka)])

    def _eksportuj_zamkniecia(self) -> None:
        if self._ekran_ksiega is None:
            return
        self._naglowek.status.pracuje("Eksportowanie zamknięć miesięcy…")
        self.kontekst_powloki.wyslij(
            self._watek, _POL_EKSPORT_ZAMKNIEC, polecenia.eksportuj_zamkniecia, opis="Eksport zamknięć KPiR"
        )

    def _eksportuj_ksiege(self) -> None:
        # Nieosiągalne bez ekranu KPiR (to jego przycisk wywołuje tę
        # metodę), ale warunek zostaje: metoda jest publiczną powierzchnią
        # okna dla testów i `zrzuty_gui.py`, a eksport KPiR z podmiotu na
        # księgach handlowych zapisałby plik z pustą księgą, której ten
        # podmiot w ogóle nie prowadzi.
        if self._ekran_ksiega is None:
            return
        rok = int(self._okres[:4])
        # Rok zapamiętany przy zleceniu: komunikat o pustej księdze mówi o roku, za który zapytano.
        self._rok_eksportu_ksiegi = rok
        self._naglowek.status.pracuje(f"Eksportowanie księgi za rok {rok}…")
        self.kontekst_powloki.wyslij(
            self._watek, _POL_EKSPORT, polecenia.eksportuj_ksiege, rok
        )

    # --- nawigacja z wnętrza ekranu ---

    def pokaz_po_przeladowaniu(self, cel: str, komunikat: str) -> None:
        """Po przeładowaniu configu (`PrzelacznikPodmiotu.przeladuj_config`): otwiera ekran `cel` i pokazuje,
        co zrobiono, albo że wynik zapisu jest nieznany. Komunikat to okno, a nie cicha zmiana ekranu: właściciel ma go zobaczyć."""
        self._pokaz_ekran(cel)
        QMessageBox.information(self, "Dane firmy", komunikat)

    def _pokaz_ekran(self, klucz: str) -> None:
        """Pokazuje ekran o KLUCZU ekranu (`uslugi.nawigacja`): stos, zakładkę i pozycję menu.

        Wejście na ekran czyta dane tylko tego ekranu. Nieznany klucz jest cichy, bo pasek procesu
        i cele Skrzynki wołają tu z danych, a rozjazd tabeli łapie asercja przy budowie okna."""
        numer = self._numer_ekranu.get(klucz)
        if numer is None:
            return
        self._stos_ekranow.setCurrentIndex(numer)
        self._biezacy_ekran = klucz
        self._wejscie_na_ekran(self._stos_ekranow.widget(numer))
        self._zaznacz_w_menu(klucz)

    def _wybrano_pozycje(self, klucz_pozycji: str) -> None:
        """Klik w pozycję menu otwiera jej pierwszą zakładkę."""
        for pozycja in self._menu:
            if pozycja.klucz == klucz_pozycji and pozycja.zakladki:
                self._pokaz_ekran(pozycja.zakladki[0].ekran)
                return

    def _zaznacz_w_menu(self, klucz_ekranu: str) -> None:
        """Ustawia pozycję i zakładkę menu na ekran, który właśnie widać. Ekranu spoza menu nie zaznacza."""
        for pozycja in self._menu:
            for zakladka in pozycja.zakladki:
                if zakladka.ekran == klucz_ekranu:
                    self._nawigacja.zaznacz(pozycja.klucz)
                    self._pasek_zakladek.ustaw(pozycja.zakladki)
                    self._pasek_zakladek.zaznacz(zakladka.klucz)
                    return
        self._nawigacja.zaznacz("")
        self._pasek_zakladek.ustaw(())

    def _odswiez_menu(self) -> None:
        """Menu podmiotu w miesiącu nagłówka czyta wątek (`polecenia.pobierz_menu`), okno go nie liczy."""
        self.kontekst_powloki.wyslij(self._watek, _POL_MENU, polecenia.pobierz_menu, self._okres)

    def _pokaz_ekran_z_skrzynki(self, cel: str) -> None:
        """Wiersz Skrzynki pracy prowadzi do ekranu naprawy.

        Ładunkiem sygnału jest ETYKIETA celu z warstwy usług, nie klucz ekranu.
        Tłumaczy ją `_cele_skrzynki`, policzone przy budowie okna z `uslugi.nawigacja.ekran_celu`.
        Nieznana etykieta jest cicha: zapadka na rozjazd stoi przy budowie okna."""
        klucz = self._cele_skrzynki.get(cel)
        if klucz is not None:
            self._pokaz_ekran(klucz)

    def _wybrano_w_menu_firmy(self, klucz: str) -> None:
        """Pozycja menu pod nazwą firmy: „O programie” albo sprawdzenie wersji; inne klucze to ekrany.

        Rozdzielenie jest tutaj, bo to `OknoGlowne` wie, co jest ekranem; widżet nagłówka zna wyłącznie klucze."""
        if klucz == _KLUCZ_O_PROGRAMIE:
            pokaz_o_programie(self, self._fakty_o_programie())
            return
        if klucz == _KLUCZ_AKTUALIZACJA:
            self._sprawdz_aktualizacje(przy_starcie=False)
            return
        self._pokaz_ekran(klucz)

    def _fakty_o_programie(self) -> list[tuple[str, str]]:
        """Treść okna „O programie" — WYŁĄCZNIE to, co program o sobie
        wie na pewno.

        Nie ma tu autora, licencji ani adresu strony: żadnej z tych
        rzeczy program nie zna z własnego stanu, a wpisane na sztywno
        stałyby się kolejnym napisem, który nikt nie odświeża. Jest za to
        zdanie o braku kont — bo awatar w pasku górnym wygląda jak
        awatar zalogowanego użytkownika i to zdanie jest jedynym
        miejscem, gdzie program prostuje to wprost (patrz
        `powloka.MenuFirmy`)."""
        sciezka_config = self._cfg.sciezka_config
        return [
            ("Wersja", __version__),
            ("Podmiot", f"{self._nazwa_firmy} — NIP {self._cfg.firma_nip}"),
            ("Rok podatkowy", str(int(self._okres[:4]))),
            ("Środowisko KSeF", self._stan.ksef_srodowisko),
            ("Katalog danych", str(self._cfg.katalog_glowny)),
            (
                "Plik konfiguracji",
                str(sciezka_config) if sciezka_config else "NIE WIADOMO",
            ),
            ("Katalog logów", str(znajdz_katalog_logow())),
            (
                "Konta użytkowników",
                "brak — program jednostanowiskowy, awatar oznacza właściciela "
                "działalności, nie zalogowaną osobę",
            ),
        ]


    # --- aktualizacja programu (menu pod awatarem, start z flagą) ---

    def _sprawdz_aktualizacje(self, *, przy_starcie: bool) -> None:
        """Zleca sprawdzenie GitHub Releases przez wątek bazy.

        Sieć idzie przez `WatekBazy` jak każde polecenie: wątek
        interfejsu nie łączy się z niczym sam. Różne id polecenia
        (`_POL_AKTUALIZACJA` vs `_POL_AKTUALIZACJA_START`) biorą się z
        różnych SKUTKÓW na ekranie: ręczne sprawdzenie pokazuje wynik w
        oknie komunikatu, startowe tylko w pasku statusu.
        """
        id_polecenia = (
            _POL_AKTUALIZACJA_START if przy_starcie else _POL_AKTUALIZACJA
        )
        if not przy_starcie:
            self._naglowek.status.pracuje("Sprawdzanie nowej wersji…")
        self.kontekst_powloki.wyslij(
            self._watek,
            id_polecenia,
            polecenia.sprawdz_aktualizacje_programu,
            wersja_okna=__version__,
            opis="Sprawdzenie nowej wersji programu (GitHub Releases)",
        )

    def _wersja_do_komunikatu(self, lokalna: str) -> str:
        """Czyja wersja jest w komunikacie. W trybie zdalnym zlecenie wykonuje serwer, ale
        porównuje się wersję tego okna, więc komunikat mówi to wprost."""
        if self._watek.tryb_zdalny:
            return f"okna na tym komputerze: {lokalna}"
        return lokalna

    def _pokaz_wynik_aktualizacji(
        self, wynik: WynikSprawdzenia, *, przy_starcie: bool
    ) -> None:
        """Wynik sprawdzenia: okno komunikatu po ręcznym zleceniu, pasek
        statusu po startowym. Sprawdzenie niczego nie zmienia, więc
        porażka (sieć, odpowiedź bez numeru) jest komunikatem, nie
        wyjątkiem — szczegół zostawia wpis `aktualizacja_sprawdz` w
        dzienniku.
        """
        if wynik.blad is not None or wynik.najnowsza is None:
            powod = wynik.blad or "odpowiedź GitHuba nie zawiera numeru wersji"
            if przy_starcie:
                self._naglowek.status.blad(
                    "Sprawdzenie nowej wersji się nie powiodło."
                )
            else:
                QMessageBox.warning(
                    self,
                    "Sprawdzanie nowej wersji",
                    f"Nie udało się sprawdzić: {powod}",
                )
                self._naglowek.status.gotowe("Sprawdzanie zakończone.")
            return
        if not wynik.jest_nowa:
            self._naglowek.status.gotowe(
                f"Program jest aktualny (wersja {self._wersja_do_komunikatu(wynik.lokalna)})."
            )
            if not przy_starcie:
                QMessageBox.information(
                    self,
                    "Sprawdzanie nowej wersji",
                    f"Program jest aktualny (wersja {self._wersja_do_komunikatu(wynik.lokalna)}).",
                )
            return
        if przy_starcie:
            # Bez okna komunikatu na starcie: program dopiero się otwiera,
            # a modal kazałby go odklikać, zanim cokolwiek widać. Pasek
            # statusu nie wygasa (stan błędu), więc informacja zostaje.
            self._naglowek.status.blad(
                f"Dostępna nowa wersja {wynik.najnowsza} — menu użytkownika → "
                "Sprawdź nową wersję."
            )
            return
        okno = QMessageBox(self)
        okno.setWindowTitle("Nowa wersja programu")
        okno.setText(
            f"Dostępna nowa wersja: {wynik.najnowsza} (bieżąca: {self._wersja_do_komunikatu(wynik.lokalna)}).\n\n"
            "Zanim zainstalujesz nową wersję, zrób kopię bazy.\n"
            f"{wynik.adres or ''}"
        )
        przycisk_kopii = okno.addButton(
            "Zrób kopię przed aktualizacją", QMessageBox.ButtonRole.AcceptRole
        )
        okno.addButton("Zamknij", QMessageBox.ButtonRole.RejectRole)
        okno.exec()
        if okno.clickedButton() is przycisk_kopii:
            self._zrob_kopie_przed_aktualizacja(wynik.najnowsza)

    def _zrob_kopie_przed_aktualizacja(self, wersja_docelowa: str) -> None:
        """Zlecenie kopii PRZED aktualizacją — ta sama funkcja co
        `aktualizacja kopia` w konsoli (reguła 4); wersja docelowa pochodzi
        z wyniku sprawdzenia, którego przycisk otworzył ten przepływ.
        """
        self._naglowek.status.pracuje(
            f"Kopia bazy przed aktualizacją do {wersja_docelowa}…"
        )
        self.kontekst_powloki.wyslij(
            self._watek,
            _POL_AKTUALIZACJA_KOPIA,
            polecenia.zrob_kopie_przed_aktualizacja,
            wersja_docelowa,
            opis=f"Kopia bazy przed aktualizacją do {wersja_docelowa}",
        )


    # --- routing wyników ---

    def _chwila_danych_pulpitu(self) -> datetime | None:
        """Chwila, na którą datuje się dane Pulpitu. Lokalna baza czyta na bieżąco, więc chwila to
        teraz (czas polski). Okno zdalne czyta Pulpit z kopii ksiąg, więc dane są z chwili pobrania."""
        if not isinstance(self._watek, WatekZdalny):
            return czas_w_polsce(datetime.now(UTC).isoformat())
        pobrano = self._watek.aktualny_stan_kopii.pobrano
        assert pobrano is not None, "okno zdalne ma kopię z datą, zanim odczyta Pulpit"
        return czas_w_polsce(pobrano.isoformat())

    def _dopisz_chwile_danych(self) -> None:
        """Podpowiedź statusu niesie datę danych Pulpitu. Data leży w polu okna, więc
        kolejny komunikat „gotowe” (np. z księgi) nie ją kasuje."""
        if self._chwila_pulpitu is None:
            return
        self._naglowek.status.ustaw_podpowiedz_spoczynku(f"Dane z {self._chwila_pulpitu:%d.%m.%Y, %H:%M}")

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi: wynik zlecony PRZED przełączeniem
        # podmiotu opisuje księgę kogoś innego niż ta, którą okno pokazuje
        # teraz, więc nie wolno go wpuścić na ekran. Sprawdzenie jest
        # pierwszą instrukcją metody, przed jakimkolwiek `setText`.
        if not self.kontekst_powloki.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_MENU:
            self._menu = wynik  # type: ignore[assignment]
            self._nawigacja.ustaw(self._menu, 0)
            self._zaznacz_w_menu(self._biezacy_ekran)
            return
        if id_polecenia == _POL_PULPIT:
            self._ekran_pulpit.pokaz_dane(wynik)  # type: ignore[arg-type]
            self._naglowek.status.gotowe("Pulpit zaktualizowany.")
            self._chwila_pulpitu = self._chwila_danych_pulpitu()
            self._dopisz_chwile_danych()
            self._tekst_bledu = ""
            self._odswiez_pas_stanu()
        elif id_polecenia == _POL_KSIEGA and self._ekran_ksiega is not None:
            self._ekran_ksiega.ustaw_wiersze(self._rok_ksiegi, wynik)  # type: ignore[arg-type]
            self._naglowek.status.gotowe("Księga zaktualizowana.")
            self._dopisz_chwile_danych()
        elif id_polecenia == _POL_PRZYCHOD:
            if isinstance(wynik, uslugi_kpir.WynikZaksiegowaniaPrzychodu):
                zdanie = f"Zaksięgowano przychód jako wpis KPiR id={wynik.wpis_id}."
                if wynik.ostrzezenie is not None:
                    zdanie = f"{zdanie}\n{wynik.ostrzezenie}"
                QMessageBox.information(self, "Przychód zaksięgowany", zdanie)
            self._naglowek.status.gotowe("Przychód zaksięgowany w KPiR.")
            self._zlec_ksiege(int(self._okres[:4])
            )
        elif id_polecenia == _POL_WYDRUK:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Nic do wydruku",
                    f"Księga za rok {int(self._okres[:4])} nie ma wpisów, więc nie ma czego drukować.",
                )
                self._naglowek.status.gotowe("Brak wpisów do wydruku.")
            else:
                self._pokaz_plik_ksiegi(wynik)
                QMessageBox.information(
                    self,
                    "Wydruk zapisany",
                    f"Zapisano: {opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)}",
                )
                self._naglowek.status.gotowe("Wydruk KPiR zapisany.")
        elif id_polecenia == _POL_EKSPORT_ZAMKNIEC:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Nic do eksportu",
                    "Brak zamknięć miesięcy w bazie — nic do wyeksportowania.",
                )
                self._naglowek.status.gotowe("Brak zamknięć do eksportu.")
            else:
                self._pokaz_plik_ksiegi(wynik)
                QMessageBox.information(
                    self,
                    "Eksport zamknięć zapisany",
                    f"Zapisano: {opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)}",
                )
                self._naglowek.status.gotowe("Eksport zamknięć zakończony.")
        elif id_polecenia == _POL_NATURA:
            self._naglowek.status.gotowe("Wynagrodzenie w naturze zapisane.")
            self._zlec_ksiege(int(self._okres[:4])
            )
        elif id_polecenia == _POL_KOREKTA_VAT:
            if isinstance(wynik, uslugi_kpir.WynikKorektyVatPoUtracie):
                # Wpis korekty idzie do miesiąca po utracie zwolnienia, a przy utracie w grudniu
                # do stycznia następnego roku, więc księga roku bieżącego go nie pokaże. Miesiąc
                # i kwoty muszą być więc widoczne od razu, jak przy przychodzie ręcznym.
                QMessageBox.information(
                    self,
                    "Korekta kosztu o VAT zapisana",
                    f"Korekta kosztu o VAT zapisana za {wynik.miesiac}: VAT {formatuj_kwote(wynik.kwota_vat)} zł, "
                    f"koszty zmniejszone o {formatuj_kwote(wynik.redukcja)} zł, przychód {formatuj_kwote(wynik.przychod)} zł.",
                )
            self._naglowek.status.gotowe("Korekta kosztu o VAT zapisana w KPiR.")
            self._zlec_ksiege(int(self._okres[:4])
            )
        elif id_polecenia == _POL_EKSPORT:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Eksport księgi",
                    f"Brak wpisów w księdze za rok {self._rok_eksportu_ksiegi}, plik nie powstał",
                )
                self._naglowek.status.gotowe("Brak wpisów w księdze.")
            else:
                if self._panel_eksportu_ksiegi is not None:
                    self._panel_eksportu_ksiegi.ustaw_pliki([str(wynik)])
                QMessageBox.information(
                    self,
                    "Eksport zakończony",
                    f"Zapisano: {opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)}",
                )
                self._naglowek.status.gotowe("Eksport zakończony.")
        elif id_polecenia in (_POL_AKTUALIZACJA, _POL_AKTUALIZACJA_START):
            self._pokaz_wynik_aktualizacji(
                cast(WynikSprawdzenia, wynik),
                przy_starcie=id_polecenia == _POL_AKTUALIZACJA_START,
            )
        elif id_polecenia == _POL_AKTUALIZACJA_KOPIA:
            zrzut = cast(ZrzutLokalny, wynik)
            QMessageBox.information(
                self,
                "Kopia przed aktualizacją",
                f"Zrobiono kopię bazy: {zrzut.nazwa_pliku} "
                f"(SHA-256 {zrzut.sha256}).\n"
                "Możesz uruchomić instalator nowej wersji.",
            )
            self._naglowek.status.gotowe("Kopia przed aktualizacją zrobiona.")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Błąd zaległego zlecenia RÓWNIEŻ jest przemilczany, i to z tego
        # samego powodu: okno komunikatu „nie udało się wczytać księgi"
        # tuż po przełączeniu podmiotu wskazywałoby palcem na podmiot,
        # który z tą awarią nie ma nic wspólnego.
        if not self.kontekst_powloki.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PULPIT and isinstance(wyjatek, OknoError) and wyjatek.kod == "okno.brak_polaczenia":
            # Bez połączenia pulpit liczy się z kopii laptopa: zaległości VAT bez XML zakupu idą do `nie_sprawdzono`.
            # Bez okna błędu i bez stanu 5, bo brak połączenia to nie awaria odczytu.
            self.kontekst_powloki.wyslij(
                self._watek, _POL_PULPIT, polecenia.pobierz_dane_pulpitu_z_kopii, int(self._okres[:4])
            )
            return
        if id_polecenia == _POL_PULPIT:
            # Stan 5: bez
            # tego wywołania Pulpit zostawał z treścią sprzed błędu (albo
            # pusty, przy pierwszym otwarciu okna) po zamknięciu okna
            # komunikatu — nie do odróżnienia od „sprawdzone, zero
            # zaległości" (patrz `EkranPulpit.pokaz_blad`).
            self._ekran_pulpit.pokaz_blad(wyjatek)
            self._tekst_bledu = "Nie udało się wczytać danych."
            self._odswiez_pas_stanu()
        elif id_polecenia == _POL_KSIEGA:
            # Stan 5, ta sama luka co wyżej i ten sam wzorzec naprawy
            #: bez tego wywołania
            # nieudany odczyt księgi zostawiał tabelę sprzed błędu albo
            # pustą — nie do odróżnienia od roku bez wpisów. Eksport
            # (`_POL_EKSPORT`) świadomie NIE jest tu wymieniony: to
            # operacja zapisu pliku, nie odczyt danych ekranu, i jej
            # niepowodzenie nie czyni pokazanej tabeli nieprawdziwą.
            if self._ekran_ksiega is not None:
                self._ekran_ksiega.pokaz_blad(wyjatek)
        self._naglowek.status.blad("Błąd — patrz okno komunikatu.")
        pokaz_blad_domenowy(self, wyjatek)

    def _blad_sprawdzenia_startowego(self, id_polecenia: object, wyjatek: BaseException) -> None:
        """Błąd sprawdzenia wersji przy starcie nie otwiera okna błędu: program dopiero się
        otwiera (patrz `_pokaz_wynik_aktualizacji`). Brak połączenia z serwerem w trybie zdalnym
        kończy się tak samo i zostaje w pasku statusu, z pierwszą linią powodu."""
        if not self.kontekst_powloki.przyjmij(id_polecenia):
            return
        powod = str(wyjatek).strip().split("\n", 1)[0] or type(wyjatek).__name__
        self._naglowek.status.blad(f"Sprawdzenie nowej wersji się nie powiodło: {powod}")

    # --- reakcja na zmiany w Ustawieniach ---

    def _zmien_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka obowiązuje cały program. Ekrany miesięczne dostają go
        przez `ustaw_okres` i czytają dane za niego. Widoczny ekran odczytuje od razu,
        ukryty dostaje znacznik i czyta dopiero przy wejściu (`_doczytaj`)."""
        rok_przed = int(self._okres[:4])
        self._okres = okres
        self._naglowek.ustaw_okres(okres)
        self._pasek_powrotu.ustaw(okres, self._okres_startowy)
        self._rozeslij_okres()
        self._odswiez_menu()
        if int(okres[:4]) != rok_przed:
            # Pulpit i Księga biorą rok z okna: bez odczytu zostałyby na starym roku.
            self._odswiez_dane()
            return
        for ekran in self._ekrany_miesieczne():
            self._do_odswiezenia.add(ekran)
        self._doczytaj(self._stos_ekranow.currentWidget())

    def _zlec_ksiege(self, rok: int) -> None:
        """Odczyt KPiR za `rok`. Rok zapamiętany tutaj, bo odpowiedź ma opisywać rok zlecenia."""
        self._rok_ksiegi = rok
        self.kontekst_powloki.wyslij(self._watek, _POL_KSIEGA, polecenia.pobierz_wiersze_ksiegi, rok)

    def _rozeslij_okres(self) -> None:
        """Miesiąc z nagłówka wchodzi do wszystkich ekranów miesięcznych. Samo wpisanie,
        bez odczytu: odczyt zleca `odswiez` na widocznym ekranie albo przy wejściu.
        SME nie jest na liście miesięcznej (czyta rok, nie miesiąc), ale jego rok też idzie za nagłówkiem."""
        for ekran in (*self._ekrany_miesieczne(), self._ekran_sme):
            ustaw = getattr(ekran, "ustaw_okres", None)
            if ustaw is not None:
                ustaw(self._okres)

    def _ekrany_miesieczne(self) -> tuple[Any, ...]:
        """Ekrany, które czytają dane za miesiąc z nagłówka. SME czyta rok, więc jest poza listą:
        odwieża się przy wejściu i w `_odswiez_dane`, czyli też przy zmianie roku."""
        kandydaci = (
            self._ekran_bank,
            self._ekran_podatki,
            self._ekran_ryczalt,
            self._ekran_zamkniecia,
            self._ekran_faktury,
            self._ekran_faktury_zakupu,
            self._ekran_vat_jpk,
            self._ekran_ustawienia,
            self._ekran_dokumenty,
            self._ekran_kontrola_miesiaca,
            self._ekran_wyliczenia_miesiaca,
            self._ekran_wysylki_miesiaca,
            self._ekran_podatki_lokalne,
            self._ekran_platnosci_miesiaca,
            self._ekran_podsumowanie_miesiaca,
            self._ekran_zamkniecie_krok7,
            self._ekran_remanenty,
            self._ekran_ile_odlozyc,
            self._ekran_lista_plac,
            self._ekran_dra_rca_platnika,
            self._ekran_vat_ue,
            self._ekran_skrzynka,
            self._ekran_wspolnicy_spolki,
            self._ekran_cit,
        )
        return tuple(ekran for ekran in kandydaci if ekran is not None)

    def odswiez_po_zapisie(self) -> None:
        """Po zapisie danych: widoczny ekran i Pulpit czytają od nowa, reszta ekranów miesięcznych
        jest oznaczona do odczytu i doczyta się przy wejściu."""
        self._odswiez_dane()

    def _doczytaj(self, ekran: Any) -> None:
        """Ekran oznaczony jako nieaktualny czyta dane dopiero, gdy go pokazano."""
        if ekran in self._do_odswiezenia:
            self._do_odswiezenia.discard(ekran)
            odswiez = getattr(ekran, "odswiez", None)
            if odswiez is not None:
                odswiez()

    def tekst_kopii(self) -> str:
        """Napis o wieku kopii z serwera, tak jak stoi w pasie stanu (dla testów i zrzutów)."""
        return self._tekst_kopii

    def odswiez_kopie_z_pasa(self) -> None:
        """Klik w „Odśwież kopię” na pasie stanu (dla testów)."""
        self._pas_stanu.przycisk_odswiez.click()

    def _pokaz_stan_kopii(self, stan: StanKopii) -> None:
        """Wiek kopii z serwera w pasie stanu. Przyczyna i stan pobierania idą do przycisku i podpowiedzi."""
        _, self._tekst_kopii = napis_pigulki(stan, datetime.now(UTC))
        self._stan_kopii = stan
        self._odswiez_pas_stanu()

    def _odswiez_pas_stanu(self) -> None:
        """Błąd odczytu idzie jako „blad”; inaczej wiek kopii i KSeF próbny w jednym
        pasie „uwaga”. Pusty pas się chowa."""
        if self._tekst_bledu:
            self._pas_stanu.ustaw(self._tekst_bledu, "blad")
            return
        czesci = [czesc for czesc in (self._tekst_kopii, self._tekst_srodowiska) if czesc]
        if self._stan_kopii is not None:
            self._pas_stanu.ustaw_kopie(self._stan_kopii, "  ·  ".join(czesci))
            return
        self._pas_stanu.ustaw("  ·  ".join(czesci), "uwaga")

    def _srodowisko_zmienione(self, srodowisko: str) -> None:
        self._tekst_srodowiska = _TEKST_PROBNY if srodowisko == "test" else ""
        self._odswiez_pas_stanu()
        # Plakietka w pasku górnym i pasek na całą szerokość pokazują to
        # samo dwa razy — celowo (patrz docstring `pasek_srodowiska.py`).
        # Skoro tak, to muszą się zmieniać RAZEM: rozjazd, w którym pasek
        # mówi PRODUKCJA, a plakietka TEST, byłby gorszy niż brak jednego
        # z nich.
        self._naglowek.ustaw_srodowisko(srodowisko)
        self.setWindowTitle(tytul_okna(self._nazwa_firmy, srodowisko))

    # --- reakcja na zmianę podmiotu ---

    def pokaz_ostrzezenie_startowe(self, tekst: str) -> None:
        """Napis w pasku statusu nagłówka, gdy okno wstaje z niepełną
        wiedzą — dziś jedyny przypadek to nieczytelny rejestr podmiotów
        (`gui.przelaczanie.pozycje_podmiotow`). Nie okno komunikatu:
        program jest sprawny, tylko lista firm w nagłówku jest krótsza
        niż powinna, a modal na starcie kazałby to odklikać, zanim
        cokolwiek widać. Ostrzeżenie jest przypięte: odpowiedzi „gotowe” z wątku go nie zasłaniają."""
        self._naglowek.status.przypnij(tekst)

    def _podmiot_wybrany_w_naglowku(self, entity_id: str) -> None:
        """Użytkownik wskazał podmiot na liście w nagłówku.

        Okno NIE zmienia kontekstu powłoki przed decyzją. Gdyby zmieniło,
        wymiana kontekstu zlecałaby odczyty na starym wątku (`_podmiot_zmieniony`),
        a licznik zleceń w toku odmawiałby potem własnego przełączenia. Decyzję
        podejmuje `gui.przelaczanie.PrzelacznikPodmiotu`: przy zleceniu w toku
        odmawia, przy zgodzie zamyka to okno i otwiera nowe. Wskazanie tej samej
        firmy nie robi nic.

        Samego przełączenia okno NIE wykonuje: wymiana obejmuje to okno,
        więc musi ją prowadzić ktoś, kto przeżyje jego rozbiórkę
        (`gui.przelaczanie.PrzelacznikPodmiotu`)."""
        if entity_id == self.kontekst_powloki.entity_id:
            return
        self.zadano_przelaczenie_podmiotu.emit(entity_id)

    def przywroc_podmiot(self, entity_id: str) -> None:
        """Przestawia listę w nagłówku z powrotem na firmę, którą okno otworzyło.

        Wołane przez `gui.przelaczanie.PrzelacznikPodmiotu`, gdy przełączenie
        zostało odmówione. Kontekst powłoki przy odmowie się nie zmienia
        (patrz `_podmiot_wybrany_w_naglowku`), więc cofa się tylko pozycja,
        którą użytkownik wskazał.

        Lista w nagłówku przestawiana jest bez emisji `podmiot_wybrany`, bo
        inaczej cofnięcie uruchomiłoby ponowną próbę przełączenia."""
        self._naglowek.wybor_podmiotu.ustaw_podmiot(entity_id)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Wywoływane PO podbiciu rewizji przez `KontekstPowloki`, więc w
        chwili wejścia tutaj wszystkie zlecenia w locie są już nieaktualne
        i ich odpowiedzi zostaną odrzucone w `_wynik_gotowy`/`_blad`.
        Kolejność ma znaczenie: gdyby odświeżenie szło przed podbiciem,
        nowe zlecenia dostałyby starą rewizję i unieważniłyby same
        siebie."""
        self._naglowek.status.pracuje(f"Przełączanie na podmiot {entity_id}…")
        # Po zmianie firmy ekrany miesięczne (także CIT) dostają miesiąc ponownie:
        # ich pola i wyniki liczone dla poprzedniej firmy są już nieaktualne.
        self._rozeslij_okres()
        self._odswiez_dane()
