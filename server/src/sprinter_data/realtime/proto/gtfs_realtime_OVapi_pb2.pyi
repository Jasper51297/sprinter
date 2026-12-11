from . import gtfs_realtime_pb2 as _gtfs_realtime_pb2
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Optional as _Optional

DESCRIPTOR: _descriptor.FileDescriptor
OVAPI_TRIPDESCRIPTOR_FIELD_NUMBER: _ClassVar[int]
ovapi_tripdescriptor: _descriptor.FieldDescriptor
OVAPI_VEHICLE_POSITION_FIELD_NUMBER: _ClassVar[int]
ovapi_vehicle_position: _descriptor.FieldDescriptor
OVAPI_TRIP_UPDATE_FIELD_NUMBER: _ClassVar[int]
ovapi_trip_update: _descriptor.FieldDescriptor
OVAPI_STOP_TIME_UPDATE_FIELD_NUMBER: _ClassVar[int]
ovapi_stop_time_update: _descriptor.FieldDescriptor
OVAPI_VEHICLE_DESCRIPTOR_FIELD_NUMBER: _ClassVar[int]
ovapi_vehicle_descriptor: _descriptor.FieldDescriptor

class OVapiTripDescriptor(_message.Message):
    __slots__ = ("realtime_trip_id", "trip_short_name", "commercial_mode_id")
    REALTIME_TRIP_ID_FIELD_NUMBER: _ClassVar[int]
    TRIP_SHORT_NAME_FIELD_NUMBER: _ClassVar[int]
    COMMERCIAL_MODE_ID_FIELD_NUMBER: _ClassVar[int]
    realtime_trip_id: str
    trip_short_name: str
    commercial_mode_id: str
    def __init__(self, realtime_trip_id: _Optional[str] = ..., trip_short_name: _Optional[str] = ..., commercial_mode_id: _Optional[str] = ...) -> None: ...

class OVapiVehiclePosition(_message.Message):
    __slots__ = ("delay",)
    DELAY_FIELD_NUMBER: _ClassVar[int]
    delay: int
    def __init__(self, delay: _Optional[int] = ...) -> None: ...

class OVapiTripUpdate(_message.Message):
    __slots__ = ("trip_headsign",)
    TRIP_HEADSIGN_FIELD_NUMBER: _ClassVar[int]
    trip_headsign: str
    def __init__(self, trip_headsign: _Optional[str] = ...) -> None: ...

class OVapiStopTimeUpdate(_message.Message):
    __slots__ = ("stop_headsign", "scheduled_track", "actual_track", "station_id")
    STOP_HEADSIGN_FIELD_NUMBER: _ClassVar[int]
    SCHEDULED_TRACK_FIELD_NUMBER: _ClassVar[int]
    ACTUAL_TRACK_FIELD_NUMBER: _ClassVar[int]
    STATION_ID_FIELD_NUMBER: _ClassVar[int]
    stop_headsign: str
    scheduled_track: str
    actual_track: str
    station_id: str
    def __init__(self, stop_headsign: _Optional[str] = ..., scheduled_track: _Optional[str] = ..., actual_track: _Optional[str] = ..., station_id: _Optional[str] = ...) -> None: ...

class OVapiVehicleDescriptor(_message.Message):
    __slots__ = ("wheelchair_accessible", "vehicle_type", "vehicle_headsign")
    WHEELCHAIR_ACCESSIBLE_FIELD_NUMBER: _ClassVar[int]
    VEHICLE_TYPE_FIELD_NUMBER: _ClassVar[int]
    VEHICLE_HEADSIGN_FIELD_NUMBER: _ClassVar[int]
    wheelchair_accessible: bool
    vehicle_type: str
    vehicle_headsign: str
    def __init__(self, wheelchair_accessible: _Optional[bool] = ..., vehicle_type: _Optional[str] = ..., vehicle_headsign: _Optional[str] = ...) -> None: ...
