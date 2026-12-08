// Values that become part of a service path. Anything else is refused, so no input can
// point the request somewhere else.
export const TRIP_ID = /^[A-Za-z0-9_-]{1,64}$/;
export const STOP_CODE = /^\d{1,10}$/;
