"""Synthetic GTFS feeds for tests. Shaped after real situations found in GTFS-NL (Dec 2026)."""

from __future__ import annotations

import zipfile
from pathlib import Path


def write_feed(path: Path, files: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, body in files.items():
            zf.writestr(name, body.strip() + "\n")
    return path


# Rotterdam-like interchange: rail stop area + a separate metro stop area 45 m away with the
# same name (as stoparea:17894 / stoparea:655101), plus two far-apart metro areas both named
# "Onbekend" (as in the real feed) that must NOT be merged.
NETWORK: dict[str, str] = {
    "agency.txt": """
agency_id,agency_name,agency_url,agency_timezone
NS,NS,https://ns.example,Europe/Amsterdam
RET,RET,https://ret.example,Europe/Amsterdam
BUS,Bus,https://bus.example,Europe/Amsterdam
""",
    "routes.txt": """
route_id,agency_id,route_short_name,route_long_name,route_type
R_IC,NS,IC,Intercity,2
R_SPR,NS,SPR,Sprinter,2
R_M,RET,E,,1
R_BUS,BUS,10,,3
""",
    "calendar_dates.txt": """
service_id,date,exception_type
S1,20261214,1
S1,20261215,1
""",
    "stops.txt": """
stop_id,stop_code,stop_name,stop_lat,stop_lon,location_type,parent_station,platform_code
stoparea:rtd,rtd,Rotterdam Centraal,51.9249,4.4690,1,,
RTD6,,Rotterdam Centraal,51.9248,4.4688,0,stoparea:rtd,6
RTD13,,Rotterdam Centraal,51.9250,4.4692,0,stoparea:rtd,13
RTD14,,Rotterdam Centraal,51.9251,4.4693,0,stoparea:rtd,14
stoparea:rtdm,Rotterdam,Rotterdam Centraal,51.9253,4.4692,1,,
RTDM,,Rotterdam Centraal,51.9253,4.4692,0,stoparea:rtdm,
stoparea:sdm,sdm,Schiedam Centrum,51.9216,4.4092,1,,
SDM1,,Schiedam Centrum,51.9216,4.4092,0,stoparea:sdm,1
stoparea:ut,ut,Utrecht Centraal,52.0894,5.1100,1,,
UT11,,Utrecht Centraal,52.0890,5.1095,0,stoparea:ut,11
stoparea:far,,Onbekend,51.9900,4.6000,1,,
FARM,,Onbekend,51.9900,4.6000,0,stoparea:far,
stoparea:far2,,Onbekend,52.1000,4.3000,1,,
FAR2M,,Onbekend,52.1000,4.3000,0,stoparea:far2,
BUSSTOP,,Some street,51.9300,4.4700,0,,
""",
    "trips.txt": """
route_id,service_id,trip_id,realtime_trip_id,trip_headsign,trip_short_name,trip_long_name,shape_id
R_SPR,S1,T5015,IFF:SPR:5015,Dordrecht,5015,Sprinter,
R_IC,S1,T28527,IFF:IC:28527,Leeuwarden,28527,Intercity,
R_IC,S1,T999,IFF:IC:999,Elsewhere,999,Intercity,
R_M,S1,TM,RET:E:1,Onbekend,1,,
R_M,S1,TM2,RET:E:2,Onbekend,2,,
R_IC,S1,TLATE,IFF:IC:777,Rotterdam Centraal,777,Intercity,
R_IC,S1,TSHORT,IFF:IC:888,Nowhere,888,Intercity,
R_BUS,S1,TBUS,BUS:1,Town,1,,
""",
    "stop_times.txt": """
trip_id,stop_sequence,stop_id,arrival_time,departure_time,pickup_type,drop_off_type
T5015,1,SDM1,07:59:00,07:59:00,0,1
T5015,5,RTD6,08:03:00,08:05:00,0,0
T5015,9,UT11,08:50:00,08:50:00,1,0
T28527,1,RTD14,,08:05:00,0,1
T28527,12,UT11,08:42:00,08:48:00,1,0
T999,1,RTD13,08:05:00,08:05:00,0,1
T999,2,UT11,08:55:00,08:55:00,1,0
TM,1,RTDM,08:10:00,08:10:00,0,1
TM,2,FARM,08:30:00,08:30:00,1,0
TM2,1,FAR2M,09:00:00,09:00:00,0,1
TM2,2,FARM,09:20:00,09:20:00,1,0
TLATE,1,SDM1,24:10:00,24:10:00,0,1
TLATE,2,RTD6,24:15:00,24:15:00,1,0
TSHORT,1,RTD6,10:00:00,10:00:00,0,0
TBUS,1,BUSSTOP,08:00:00,08:00:00,0,1
TBUS,2,BUSSTOP,08:10:00,08:10:00,1,0
""",
    "transfers.txt": """
from_stop_id,to_stop_id,from_route_id,to_route_id,from_trip_id,to_trip_id,transfer_type,min_transfer_time
RTD6,RTD14,,,,,2,180
RTD6,RTD14,,,T5015,T28527,1,
RTD6,RTD13,,,T5015,,3,
RTD13,RTD6,,,,T28527,,
RTD6,RTD13,R_SPR,R_IC,,,0,
BUSSTOP,RTD6,,,,,0,
""",
    "feed_info.txt": """
feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,feed_end_date,feed_version
OVapi,http://ovapi.example,nl,20261214,20261215,test-1
""",
}
