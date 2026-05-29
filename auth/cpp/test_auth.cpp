// Inkbird INT-12-BW / INT-14-BW BLE auth response generator (ESPHome-friendly).
//
// Drop the body of inkbird_build_verify() into an ESPHome `lambda:` (or keep it
// as a helper). It reproduces Idt34Helper.getBleGetVerifyCode() from the
// decompiled app. Validated bit-exact against all 17 captured vectors.
//
// Handshake on control char 0xFF02 (each frame is <len><type><payload...>):
//   write  01 fb                  -> ask device for a challenge
//   notify 07 fb <6 bytes>        -> 07 = length, fb = type, 6 challenge bytes
//   write  08 fc <7 bytes>        -> 08 = length, fc = type, verify body below
//
// The 7-byte body is the phone's wall-clock time (NOT device uptime) plus one
// CRC byte that folds in the challenge. Layout:
//   [0]=ms%1000 low  [1]=ms%1000 high
//   [2..5]=epoch_seconds little-endian (uint32)
//   [6]=CRC8/DVB-S2 over { body[0..5], CRC8/DVB-S2(body[0..5]), CRC8/CDMA2000(challenge) }

#include <cstdint>
#include <cstddef>
#include <vector>

// Non-reflected MSB-first CRC-8 (RefIn=RefOut=false, XorOut=0 for both variants).
static uint8_t crc8(const uint8_t *data, size_t len, uint8_t poly, uint8_t init) {
  uint8_t crc = init;
  for (size_t i = 0; i < len; i++) {
    crc ^= data[i];
    for (int b = 0; b < 8; b++)
      crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ poly) : (uint8_t)(crc << 1);
  }
  return crc;
}
static inline uint8_t crc8_dvbs2(const uint8_t *d, size_t n)    { return crc8(d, n, 0xD5, 0x00); }
static inline uint8_t crc8_cdma2000(const uint8_t *d, size_t n) { return crc8(d, n, 0x9B, 0xFF); }

// challenge      : the 6 bytes that followed "07 fb"
// epoch_seconds  : your bridge's current Unix time in seconds (e.g. from SNTP)
// millis_rem     : milliseconds part 0..999 (use 0 if you have no sub-second clock)
// Returns the 7-byte body to send after "08 fc".
std::vector<uint8_t> inkbird_build_verify(const std::vector<uint8_t> &challenge,
                                          uint32_t epoch_seconds,
                                          uint16_t millis_rem) {
  uint8_t body[7];
  body[0] = (uint8_t)(millis_rem & 0xFF);
  body[1] = (uint8_t)((millis_rem >> 8) & 0xFF);
  body[2] = (uint8_t)(epoch_seconds & 0xFF);
  body[3] = (uint8_t)((epoch_seconds >> 8) & 0xFF);
  body[4] = (uint8_t)((epoch_seconds >> 16) & 0xFF);
  body[5] = (uint8_t)((epoch_seconds >> 24) & 0xFF);

  uint8_t buf8[8];
  for (int i = 0; i < 6; i++) buf8[i] = body[i];
  buf8[6] = crc8_dvbs2(body, 6);
  buf8[7] = crc8_cdma2000(challenge.data(), challenge.size());
  body[6] = crc8_dvbs2(buf8, 8);

  return std::vector<uint8_t>(body, body + 7);
}

// Convenience: full frame written to FF02, including the leading length+type.
std::vector<uint8_t> inkbird_build_fc_frame(const std::vector<uint8_t> &challenge,
                                            uint32_t epoch_seconds,
                                            uint16_t millis_rem) {
  std::vector<uint8_t> body = inkbird_build_verify(challenge, epoch_seconds, millis_rem);
  std::vector<uint8_t> frame;
  frame.push_back((uint8_t)(body.size() + 1)); // length counts the 0xFC type byte -> 0x08
  frame.push_back(0xFC);
  frame.insert(frame.end(), body.begin(), body.end());
  return frame;
}

#ifdef INKBIRD_AUTH_TEST
#include <cstdio>
#include <cstring>
struct V { const char *ch; const char *rsp; };
static const V VEC[] = {
  {"2a19e11e78aa","e2019f5a186a78"},{"5d734b60667d","2100e45a186a9c"},
  {"47377c8de21e","a401135b186aa5"},{"596c67b2e5d3","80003a5b186a8f"},
  {"cb6ec0dcf745","1e02665b186a54"},{"b5af2104872d","41038f5b186a78"},
  {"ffa2421a66a9","2b00a75b186a24"},{"8950e5402fc7","2f02cf5b186a85"},
  {"6ba0ca5c6ee9","2103ec5b186a10"},{"2daa38762211","d201075c186a2b"},
  {"a00e0f1e07ce","92009259186afd"},{"b806c756e057","0e03cd57186aa1"},
  {"4a6db7788717","7201f157186a87"},{"ec7039b602f2","64033158186a4c"},
  {"3e3548d38de7","52015058186ae8"},{"b0b70b26dcec","6d01265d186a2a"},
  {"d228101ad821","aa02325f186aa0"},
};
static std::vector<uint8_t> hx(const char *s){std::vector<uint8_t> v;for(size_t i=0;s[i]&&s[i+1];i+=2){auto f=[](char c){return c<='9'?c-'0':(c|32)-'a'+10;};v.push_back((uint8_t)((f(s[i])<<4)|f(s[i+1])));}return v;}
int main(){
  int ok=0,n=sizeof(VEC)/sizeof(VEC[0]);
  for(int k=0;k<n;k++){
    auto ch=hx(VEC[k].ch); auto rsp=hx(VEC[k].rsp);
    uint32_t epoch=rsp[2]|(rsp[3]<<8)|(rsp[4]<<16)|((uint32_t)rsp[5]<<24);
    uint16_t rem=(uint16_t)((rsp[1]<<8)|rsp[0]);
    auto out=inkbird_build_verify(ch,epoch,rem);
    bool match=(memcmp(out.data(),rsp.data(),7)==0);
    ok+=match;
    printf("%s -> got ", VEC[k].rsp); for(auto b:out) printf("%02x",b);
    printf("  %s\n", match?"OK":"FAIL");
  }
  printf("\n%d/%d vectors pass\n",ok,n);
  return ok==n?0:1;
}
#endif
