import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/models.dart';
import 'package:sidekick_app/core/storage.dart';

http.Response _json(Object o) =>
    http.Response(jsonEncode(o), 200, headers: {'content-type': 'application/json; charset=utf-8'});

Map<String, dynamic> _prod(String biz) => {
      'product_id': 'p-$biz', 'business_id': biz, 'version_count': 1,
      'latest_version': {
        'version_id': 'v-$biz', 'version_no': 1, 'product_id': 'p-$biz', 'business_id': biz, 'stage': 'Prarilis',
        'name': 'Produk $biz', 'description': 'd', 'industry': 'Ritel/D2C', 'price': '1000.00', 'currency': 'IDR',
        'unit': 'buah', 'target': 't', 'variants': <Map<String, dynamic>>[],
      },
    };

void main() {
  test('refreshProducts drops the answer for a workspace the owner already left', () async {
    final gate = Completer<void>();
    final client = MockClient((req) async {
      final p = req.url.path;
      if (p == '/businesses/b1/products') {
        await gate.future; // the slow request of the OLD workspace
        return _json({'products': [_prod('b1')]});
      }
      if (p == '/businesses/b2/products') return _json({'products': []});
      if (p == '/businesses/b1') return _json({'business_id': 'b1', 'name': 'Lama', 'product_count': 1, 'product_limit': 1});
      if (p == '/businesses/b2') return _json({'business_id': 'b2', 'name': 'Baru', 'product_count': 0, 'product_limit': 1});
      return http.Response('{}', 404);
    });
    final s = AppState(api: ApiClient(client: client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
    s.businesses = [Business('b1', 'Lama', 0, 1), Business('b2', 'Baru', 0, 1)];
    s.business = s.businesses.first;

    final slow = s.refreshProducts(); // in flight for b1
    await s.switchBusiness('b2'); // owner switches; b2 loads (empty)
    gate.complete();
    await slow;

    expect(s.business!.id, 'b2');
    expect(s.business!.name, 'Baru');
    expect(s.products, isEmpty); // b1's late answer did not overwrite b2
    expect(s.productsFailed, isFalse);
  });

  test('refreshProducts still applies its answer when the workspace did not change', () async {
    final client = MockClient((req) async {
      final p = req.url.path;
      if (p == '/businesses/b1/products') return _json({'products': [_prod('b1')]});
      if (p == '/businesses/b1') return _json({'business_id': 'b1', 'name': 'Lama', 'product_count': 1, 'product_limit': 1});
      return http.Response('{}', 404);
    });
    final s = AppState(api: ApiClient(client: client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
    s.business = Business('b1', 'Lama', 0, 1);
    await s.refreshProducts();
    expect(s.products.single.id, 'p-b1');
    expect(s.business!.productCount, 1);
  });
}
