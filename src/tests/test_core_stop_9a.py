"""Testy twardego stopu art. 9a ust. 3 ustawy o PIT (core.stop_9a).

"Do wbudowania w program jako twardy stop:
przy wystawianiu faktury na kontrahenta oznaczonego jako obecny lub były
pracodawca — ostrzeżenie i wymuszone potwierdzenie przed zapisem."
"""

from __future__ import annotations

import pytest

from eliczydlo.core import stop_9a

NIP_PRACODAWCY = "1234567890"
NIP_INNEGO_KONTRAHENTA = "1122003017"

def test_stop_blokuje_bez_potwierdzenia():
    with pytest.raises(stop_9a.PodatkiError):
        stop_9a.sprawdz(
            NIP_PRACODAWCY, [NIP_PRACODAWCY], potwierdzono=False
        )

def test_stop_blokuje_domyslnie_bez_argumentu_potwierdzono():
    with pytest.raises(stop_9a.PodatkiError):
        stop_9a.sprawdz(NIP_PRACODAWCY, [NIP_PRACODAWCY])

def test_stop_przepuszcza_po_jawnym_potwierdzeniu():
    # Nie podnosi wyjątku — nie ma nic do assertowania poza brakiem
    # wyjątku (funkcja nic nie zwraca celowo, patrz docstring modułu).
    stop_9a.sprawdz(NIP_PRACODAWCY, [NIP_PRACODAWCY], potwierdzono=True)

def test_kontrahent_spoza_listy_nie_jest_blokowany():
    stop_9a.sprawdz(
        NIP_INNEGO_KONTRAHENTA, [NIP_PRACODAWCY], potwierdzono=False
    )

def test_pusta_lista_pracodawcow_nic_nie_blokuje():
    # Dane testu, nie stan funkcji: `sprawdz` jest w pełni podłączona
    # (kpir/model.py, uslugi/faktury.py, faktury/wystaw.py, __main__.py,
    # każde z realnym `cfg.nip_pracodawcow`) — pusta lista tu to tylko
    # scenariusz brzegowy „właściciel jeszcze nie wpisał NIP-u
    # pracodawcy w config.toml", nie placeholder na dokończenie.
    stop_9a.sprawdz(NIP_PRACODAWCY, [], potwierdzono=False)

def test_porownanie_nip_ignoruje_formatowanie():
    # "123-456-78-90" i "1234567890" to ten sam NIP.
    assert stop_9a.czy_pracodawca("123-456-78-90", ["1234567890"]) is True
    assert stop_9a.czy_pracodawca("1234567890", ["123 456 78 90"]) is True

def test_komunikat_bledu_wymienia_nip_i_przepis():
    with pytest.raises(stop_9a.PodatkiError) as exc_info:
        stop_9a.sprawdz(NIP_PRACODAWCY, [NIP_PRACODAWCY], potwierdzono=False)
    komunikat = str(exc_info.value)
    assert NIP_PRACODAWCY in komunikat
    assert "9a" in komunikat


def test_komunikat_wymienia_liniowy_i_ryczalt():
    """Komunikat mówi o obu formach opodatkowania: liniowym (za cały rok wstecz) i ryczałcie (od dnia przychodu).

    Na starym kodzie komunikat mówi tylko o podatku liniowym, więc asercja na „ryczałt” pada."""
    with pytest.raises(stop_9a.PodatkiError) as exc_info:
        stop_9a.sprawdz(NIP_PRACODAWCY, [NIP_PRACODAWCY], potwierdzono=False)
    komunikat = str(exc_info.value)
    assert "ryczałt" in komunikat
    assert "art. 8 ust. 2" in komunikat
    assert "roku poprzed" in komunikat
    assert NIP_PRACODAWCY in komunikat
