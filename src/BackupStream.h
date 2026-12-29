#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace flash_backup {
enum class StreamResult { OK, BAD_RANGE, SOURCE, WRITE, SEAL, READBACK, HASH, MISMATCH };
constexpr bool validRange(uint32_t capacity, uint32_t offset, uint32_t bytes) {
  return bytes != 0 && offset <= capacity && bytes <= capacity - offset;
}
// Hash objects implement update(bytes,n) and finish(out32), returning bool.
// The sink must close/sync and reopen for reading in seal() before verification.
template<class ReadSource, class Write, class Seal, class ReadBack, class Hash, class Progress>
StreamResult copyVerified(size_t size, uint8_t* buffer, size_t chunk, ReadSource source,
                          Write write, Seal seal, ReadBack readBack, Hash& original,
                          Hash& saved, uint8_t* digest, Progress progress) {
  if (!size || !buffer || !chunk || !digest) return StreamResult::BAD_RANGE;
  for (size_t pos=0; pos<size;) {
    const size_t n = size-pos < chunk ? size-pos : chunk;
    if (!source(pos,buffer,n)) return StreamResult::SOURCE;
    if (!original.update(buffer,n)) return StreamResult::HASH;
    if (!write(buffer,n)) return StreamResult::WRITE;
    pos += n;
    progress(pos,size,false);
  }
  if (!seal()) return StreamResult::SEAL;
  for (size_t pos=0; pos<size;) {
    const size_t n = size-pos < chunk ? size-pos : chunk;
    if (!readBack(buffer,n)) return StreamResult::READBACK;
    if (!saved.update(buffer,n)) return StreamResult::HASH;
    pos += n;
    progress(pos,size,true);
  }
  uint8_t actual[32];
  if (!original.finish(digest) || !saved.finish(actual)) return StreamResult::HASH;
  return std::memcmp(digest,actual,32)==0 ? StreamResult::OK : StreamResult::MISMATCH;
}
}
