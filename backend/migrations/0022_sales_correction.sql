-- V1: koreksi penjualan tanpa UPDATE/DELETE. Baris dengan replaces_day=true menjadi nilai hari itu (produk, varian, tanggal);
-- baris non-kasir yang lebih lama pada hari itu tetap tersimpan tetapi tidak dihitung (aturan ada di opsdata.COUNTED).
-- Aditif; 0001-0021 tetap.
ALTER TABLE transactions ADD COLUMN replaces_day boolean NOT NULL DEFAULT false;
