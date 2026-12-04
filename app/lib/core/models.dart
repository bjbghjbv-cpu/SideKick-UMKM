class Business {
  Business(this.id, this.name, this.productCount, this.productLimit, {this.isDemo = false, this.plan = 'gratis', this.tester = false});
  final String id, name;

  /// F14 commercial plan (gratis | pro | kemitraan) and the separate hackathon tester right. The server decides; this only labels.
  final String plan;
  final bool tester;
  bool get isPro => plan == 'pro' || plan == 'kemitraan';
  bool get isKemitraan => plan == 'kemitraan';
  String get planLabel => switch (plan) { 'pro' => 'Pro', 'kemitraan' => 'Kemitraan', _ => 'Gratis' };
  final int productCount;
  final int? productLimit;

  /// Demo workspace: fixtures (Data Demo) are only allowed here.
  final bool isDemo;
  factory Business.fromJson(Map<String, dynamic> j) => Business(
      j['business_id'], j['name'], (j['product_count'] as num).toInt(), (j['product_limit'] as num?)?.toInt(),
      isDemo: j['is_demo'] == true, plan: (j['plan'] as String?) == 'penguji_hackathon' ? 'gratis' : ((j['plan'] as String?) ?? 'gratis'),
      tester: j['tester'] == true);
  bool get quotaFull => productLimit != null && productCount >= productLimit!;
}

class Variant {
  Variant(this.name, {this.price, this.unit});
  final String name;
  final String? price, unit;
  factory Variant.fromJson(Map<String, dynamic> j) => Variant(j['name'], price: j['price'], unit: j['unit']);
  Map<String, dynamic> toJson() => {'name': name, 'price': price, 'unit': unit};
}

class ProductVersion {
  ProductVersion({required this.productId, required this.versionNo, required this.stage, required this.name,
      required this.description, required this.industry, required this.price, required this.unit,
      required this.target, required this.variants, this.region});
  final String productId, stage, name, description, industry, price, unit, target;
  final String? region; // F03 optional market area; old versions have none
  final int versionNo;
  final List<Variant> variants;
  factory ProductVersion.fromJson(Map<String, dynamic> j) => ProductVersion(
      productId: j['product_id'], versionNo: j['version_no'], stage: j['stage'], name: j['name'],
      description: j['description'], industry: j['industry'], price: j['price'], unit: j['unit'],
      target: j['target'], region: j['region'] as String?, variants: [for (final v in j['variants'] as List) Variant.fromJson(v)]);
}

class Product {
  Product(this.id, this.versionCount, this.latest, {List<int>? versionNos, int? nextVersionNo})
      : versionNos = versionNos ?? [for (var i = 1; i <= versionCount; i++) i],
        nextVersionNo = nextVersionNo ?? latest.versionNo + 1;
  final String id;
  final int versionCount;
  final ProductVersion latest;

  /// Numbers of the versions that still exist (ascending). After a delete they are not 1..n, and a number is never reused.
  final List<int> versionNos;
  final int nextVersionNo;
  factory Product.fromJson(Map<String, dynamic> j) => Product(j['product_id'], j['version_count'], ProductVersion.fromJson(j['latest_version']),
      versionNos: (j['version_nos'] as List?)?.map((e) => (e as num).toInt()).toList(), nextVersionNo: (j['next_version_no'] as num?)?.toInt());
}

/// "45000.00" -> "Rp45.000"; keeps decimals only when non-zero.
String rupiah(String price) {
  final parts = price.split('.');
  final whole = parts[0].replaceAllMapped(RegExp(r'\B(?=(\d{3})+(?!\d))'), (_) => '.');
  final dec = parts.length > 1 && !RegExp(r'^0+$').hasMatch(parts[1]) ? ',${parts[1].replaceFirst(RegExp(r'0+$'), '')}' : '';
  return 'Rp$whole$dec';
}

/// "Rp45.000" + "per buah" -> "Rp45.000 per buah"; "bulan" -> "Rp45.000 / bulan" (no doubled "/ per").
String priceWithUnit(String price, String unit) {
  final u = unit.trim();
  return RegExp(r'^per\s', caseSensitive: false).hasMatch(u) ? '${rupiah(price)} $u' : '${rupiah(price)} / $u';
}
