import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';

/// A file chosen in the system dialog. [read] is only called after the size check passes.
class PickedFile {
  PickedFile(this.name, this.size, this.read);
  final String name;
  final int size;
  final Future<Uint8List> Function() read;
}

typedef CsvPicker = Future<PickedFile?> Function();

/// Opens the system file dialog (filter .csv). null = the owner closed it. Web, Android and desktop share this call.
Future<PickedFile?> pickCsvFile() async {
  final f = await FilePicker.pickFile(type: FileType.custom, allowedExtensions: const ['csv']);
  if (f == null) return null;
  return PickedFile(f.name, await f.length() ?? 0, f.readAsBytes);
}
