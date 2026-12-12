/**
 * Serial types — the shape of serial.site as the server declares it
 * (backend/common/schemas/record_aspects.py: SerialSite, SerialGeo).
 *
 * backend/tests/test_serial_site.py reads this file and fails when a key or its type differs from
 * the Pydantic class, so change both together. Every key is optional: a site holds only what is known.
 *
 * LastChecked: 2026-12-11 | WhereUsed: LineSerialsDialog (SerialUnit) | WhoCreated: Claude
 */

/** One position, in degrees and metres, and when it was read (dt: epoch ms, UTC). For a unit that
 *  moves it is where the unit was last inspected. */
export interface SerialGeo {
  lat?: number | null;
  lng?: number | null;
  altitude?: number | null;
  accuracy?: number | null;
  dt?: number | null;
}

/** Where a unit is: in a warehouse, with a customer, or installed. */
export interface SerialSite {
  geo?: SerialGeo | null;
  structure_uuid?: string;
  warehouse_id?: number | null;
  bin?: string;
  customer_id?: number | null;
  contact_id?: number | null;
  contact?: string;
}
