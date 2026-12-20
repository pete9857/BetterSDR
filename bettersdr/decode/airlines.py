"""Who is flying an aircraft, read from the callsign it sends.

An airliner's callsign is its airline's three-letter ICAO designator and a
flight number: ASA379 is Alaska Airlines flight 379, SKW3887 is SkyWest
3887. Somebody who has never seen the code reads the second form at once
and the first not at all, so the aircraft screen titles a card with it
(Amendment 27, step 4, at the user's choice).

The list is data, like the band plan. It is the carriers a receiver in North
America is likely to hear: the American and Canadian airlines, their regional
partners, the cargo carriers, the two biggest private-jet operators, and the
international airlines that fly here. An airline missing from it costs
nothing: the card keeps the callsign as it was sent, which is never wrong.
A private aircraft's callsign is its registration (N12345) and a military
one is a word and a number (RCH123), and neither matches the shape below,
so neither is ever given an airline's name.

No Qt and no I/O: a dictionary and a regular expression.
"""

from __future__ import annotations

import re

# ICAO designator -> the name the airline goes by. Written from the
# designators as they are commonly published, not checked line by line
# against ICAO's own list (Doc 8585): one wrong here misnames a card, and the
# callsign beside the name still says what was sent. A regional carrier is
# named as itself (SkyWest, Horizon), not as the brand painted on the
# aircraft, because which brand it is flying for today is not in the callsign.
AIRLINES: dict[str, str] = {
    # The United States
    "AAL": "American Airlines",
    "ASA": "Alaska Airlines",
    "DAL": "Delta Air Lines",
    "UAL": "United Airlines",
    "SWA": "Southwest Airlines",
    "JBU": "JetBlue",
    "NKS": "Spirit Airlines",
    "FFT": "Frontier Airlines",
    "HAL": "Hawaiian Airlines",
    "AAY": "Allegiant Air",
    "SCX": "Sun Country Airlines",
    "VXP": "Avelo Airlines",
    "MXY": "Breeze Airways",
    # Their regional partners
    "SKW": "SkyWest Airlines",
    "QXE": "Horizon Air",
    "RPA": "Republic Airways",
    "ENY": "Envoy Air",
    "EDV": "Endeavor Air",
    "JIA": "PSA Airlines",
    "ASH": "Mesa Airlines",
    "PDT": "Piedmont Airlines",
    "GJS": "GoJet Airlines",
    "AWI": "Air Wisconsin",
    "UCA": "CommutAir",
    "SIL": "Silver Airways",
    # Cargo
    "FDX": "FedEx",
    "UPS": "UPS",
    "GTI": "Atlas Air",
    "ABX": "ABX Air",
    "ATN": "Air Transport International",
    "PAC": "Polar Air Cargo",
    "CKS": "Kalitta Air",
    "AJT": "Amerijet",
    "CLX": "Cargolux",
    "GEC": "Lufthansa Cargo",
    # Private jets
    "EJA": "NetJets",
    "LXJ": "Flexjet",
    # Canada
    "ACA": "Air Canada",
    "JZA": "Air Canada Express",
    "ROU": "Air Canada Rouge",
    "WJA": "WestJet",
    "WEN": "WestJet Encore",
    "TSC": "Air Transat",
    "POE": "Porter Airlines",
    "FLE": "Flair Airlines",
    "SWG": "Sunwing Airlines",
    # Mexico, Central and South America
    "AMX": "Aeromexico",
    "VOI": "Volaris",
    "VIV": "Viva Aerobus",
    "CMP": "Copa Airlines",
    "AVA": "Avianca",
    "LAN": "LATAM",
    "TAM": "LATAM Brasil",
    "ARG": "Aerolineas Argentinas",
    # Europe
    "BAW": "British Airways",
    "VIR": "Virgin Atlantic",
    "AFR": "Air France",
    "KLM": "KLM",
    "DLH": "Lufthansa",
    "SWR": "Swiss",
    "AUA": "Austrian Airlines",
    "SAS": "Scandinavian Airlines",
    "FIN": "Finnair",
    "IBE": "Iberia",
    "EIN": "Aer Lingus",
    "ICE": "Icelandair",
    "TAP": "TAP Air Portugal",
    "CFG": "Condor",
    "NAX": "Norwegian",
    "EWG": "Eurowings",
    "THY": "Turkish Airlines",
    # The Middle East and Africa
    "UAE": "Emirates",
    "QTR": "Qatar Airways",
    "ETD": "Etihad Airways",
    "ELY": "El Al",
    "SVA": "Saudia",
    "ETH": "Ethiopian Airlines",
    # Asia and the Pacific
    "JAL": "Japan Airlines",
    "ANA": "All Nippon Airways",
    "KAL": "Korean Air",
    "AAR": "Asiana Airlines",
    "CPA": "Cathay Pacific",
    "EVA": "EVA Air",
    "CAL": "China Airlines",
    "CCA": "Air China",
    "CES": "China Eastern",
    "CSN": "China Southern",
    "SIA": "Singapore Airlines",
    "PAL": "Philippine Airlines",
    "HVN": "Vietnam Airlines",
    "AIC": "Air India",
    "QFA": "Qantas",
    "ANZ": "Air New Zealand",
}

# Three letters, then a flight number: a digit first, then up to four more
# digits or letters (DAL1A, SWA4051). Leading zeros are not part of how a
# flight is said, so they are dropped - SWA0123 is Southwest 123.
_CALLSIGN = re.compile(r"^([A-Z]{3})0*(\d[0-9A-Z]{0,4})$")


def flight_name(callsign: str | None) -> str | None:
    """`"Alaska Airlines 379"` for `"ASA379"`, or `None` if it is not one.

    `None` rather than the callsign back, so a caller can tell a name it
    learned from a name it already had.
    """
    if not callsign:
        return None
    match = _CALLSIGN.match(callsign.strip().upper())
    if match is None:
        return None
    airline = AIRLINES.get(match.group(1))
    if airline is None:
        return None
    return f"{airline} {match.group(2)}"


__all__ = ["AIRLINES", "flight_name"]
