"""Stan formularza i propozycja faktury dla stałego klienta.

Ostatnia faktura w tych testach wystawiona jest przez prawdziwy przepływ formularza (tryb offline),
więc propozycja czyta jej XML, a nie wiersz wpisany ręcznie do bazy."""

from __future__ import annotations

import dataclasses
from datetime import date

import pytest

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.klienci import formularze_faktury, polecenia
from eliczydlo.uslugi import formularz_faktury as uslugi_formularz
from tests.conftest import kontekst_testowy
from tests.test_polecenia_faktura_z_formularza import NIP_NABYWCY, POLA, _wystaw, cfg, conn  # noqa: F401

DZIEN = date(2026, 8, 26)
POLA_VAT = {**POLA, "tryb_vat": "vat"}
POZYCJA_SERWIS = [
    {"nazwa": "Serwis", "ilosc": "1", "jm": "szt", "cena_netto": "3 800,00", "stawka_vat": "23", "zalacznik_15": False}
]


def _ostatnia_fv(cfg, conn) -> None:
    """Ostatnia FV: serwis, 1 razy 3 800,00 zł netto, 23 %, termin 14 dni po wystawieniu, JST nie."""
    _wystaw(
        cfg,
        conn,
        kontekst_testowy("ostatnia FV stałego klienta"),
        pola=POLA_VAT,
        pozycje=POZYCJA_SERWIS,
        termin=date(2026, 9, 8),
    )


def test_propozycja_z_ostatniej_fv_podaje_pozycje_i_termin_a_jst_zostaje_do_potwierdzenia(cfg, conn):
    _ostatnia_fv(cfg, conn)

    propozycja = uslugi_formularz.propozycja_dla_nabywcy(cfg, conn, NIP_NABYWCY, DZIEN)

    assert propozycja is not None
    assert [(p.nazwa, p.ilosc, p.cena_netto, p.stawka_vat) for p in propozycja.pozycje] == [
        ("Serwis", "1", "3800,00", "23")
    ]
    assert propozycja.dni_terminu == 14
    assert dict(propozycja.do_potwierdzenia)["JST"] == "nie"

    # Formularz nie zaznacza JST z poprzedniej faktury: bez świeżej odpowiedzi zapis odmawia.
    pola_bez_jst = {k: v for k, v in POLA_VAT.items() if k not in ("jst", "gv")}
    pozycje = [dataclasses.asdict(p) for p in propozycja.pozycje]
    stan_bez_odpowiedzi = formularze_faktury.stan_formularza(
        cfg, conn, nabywca_nip=NIP_NABYWCY, pola=pola_bez_jst, pozycje=pozycje, dzisiaj=DZIEN
    )
    assert [pole for pole, _komunikat in stan_bez_odpowiedzi.bledy] == ["znaczniki JST i GV"]
    assert stan_bez_odpowiedzi.sumy is None
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="JST"):
        polecenia.podsumuj_fakture_z_formularza(
            cfg, conn, kontekst=kontekst_testowy(), nabywca_nip=NIP_NABYWCY, pola=pola_bez_jst, pozycje=pozycje
        )

    # Z świeżą odpowiedzią „nie” sumy to 3 800,00 netto, 874,00 VAT i 4 674,00 brutto.
    stan = formularze_faktury.stan_formularza(
        cfg, conn, nabywca_nip=NIP_NABYWCY, pola=POLA_VAT, pozycje=pozycje, dzisiaj=DZIEN
    )
    assert stan.bledy == ()
    assert stan.sumy == ("3800,00", "874,00", "4674,00")


@pytest.mark.parametrize(
    ("lista_pracodawcow", "ostrzezenie"),
    [
        ([NIP_NABYWCY], True),
        ([NIP_NABYWCY], True),
        ([NIP_NABYWCY], True),
        ([NIP_NABYWCY], True),
        ([], False),
    ],
    ids=["jdg-liniowa", "jdg-skala", "ryczalt", "spolka-cywilna", "sp-zoo"],
)
def test_blok_9a_jest_u_jdg_i_spolki_cywilnej_z_listy_a_nie_u_spolki_zoo(cfg, conn, lista_pracodawcow, ostrzezenie):
    cfg.dane_surowe["podatki"]["nip_pracodawcow"] = lista_pracodawcow

    stan = formularze_faktury.stan_formularza(
        cfg, conn, nabywca_nip=NIP_NABYWCY, pola=POLA_VAT, pozycje=POZYCJA_SERWIS, dzisiaj=DZIEN
    )

    assert stan.bledy == ()
    assert (stan.blok_9a is not None) is ostrzezenie


def test_stan_i_podsumowanie_z_tego_samego_formularza_daja_te_same_sumy_mpp_9a_i_oss(cfg, conn):
    cfg.dane_surowe["podatki"]["nip_pracodawcow"] = [NIP_NABYWCY]

    stan = formularze_faktury.stan_formularza(
        cfg, conn, nabywca_nip=NIP_NABYWCY, pola=POLA_VAT, pozycje=POZYCJA_SERWIS, dzisiaj=DZIEN
    )
    podsumowanie = polecenia.podsumuj_fakture_z_formularza(
        cfg, conn, kontekst=kontekst_testowy(), nabywca_nip=NIP_NABYWCY, pola=POLA_VAT, pozycje=POZYCJA_SERWIS
    )

    assert stan.sumy == (
        formatuj_kwote(podsumowanie.netto),
        formatuj_kwote(podsumowanie.vat),
        formatuj_kwote(podsumowanie.brutto),
    )
    assert stan.mpp_tekst == podsumowanie.mpp_obowiazkowy_opis
    assert stan.blok_9a == podsumowanie.ostrzezenie_9a
    assert stan.ostrzezenie_oss == podsumowanie.ostrzezenie_oss
    assert stan.blok_9a is not None
