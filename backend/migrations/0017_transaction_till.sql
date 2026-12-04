-- T8c: sumber kasir ditandai eksplisit, bukan dari awalan external_id (CSV pengguna dengan ID "csv_generik:..." tidak boleh
-- menyamar sebagai kasir). Aditif; 0001-0016 tetap. Backfill: baris dari impor yang dibuat sinkron kasir.
ALTER TABLE transactions ADD COLUMN till boolean NOT NULL DEFAULT false;
UPDATE transactions SET till = true WHERE import_id IN (SELECT import_id FROM pos_syncs WHERE import_id IS NOT NULL);
