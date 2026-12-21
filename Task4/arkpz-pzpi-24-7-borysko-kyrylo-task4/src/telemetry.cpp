#include "telemetry.h"
#include <ArduinoJson.h>
#include <Ed25519.h>
#include <cmath>
#include <cstdio>
#include <ctime>
#include <limits>

namespace pasture {
namespace {
int nibble(char c) {
  if(c>='0'&&c<='9')return c-'0';
  if(c>='a'&&c<='f')return c-'a'+10;
  if(c>='A'&&c<='F')return c-'A'+10;
  return -1;
}
std::string b64(const uint8_t* bytes,size_t n) {
  const char* table="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"; std::string out;
  for(size_t i=0;i<n;i+=3){uint32_t v=uint32_t(bytes[i])<<16;
    if(i+1<n)v|=uint32_t(bytes[i+1])<<8;
    if(i+2<n)v|=bytes[i+2];
    out+=table[(v>>18)&63];out+=table[(v>>12)&63];out+=i+1<n?table[(v>>6)&63]:'=';out+=i+2<n?table[v&63]:'=';
  }return out;
}
bool unb64(const std::string& text,uint8_t out[64]) {
  if(text.size()!=88||text.substr(86)!="==")return false;
  const std::string table="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  size_t pos=0; uint32_t bits=0;unsigned count=0;
  for(size_t i=0;i<86;++i){size_t v=table.find(text[i]);if(v==std::string::npos)return false;
    bits=(bits<<6)|uint32_t(v);count+=6;if(count>=8){count-=8;if(pos>=64)return false;out[pos++]=uint8_t(bits>>count);}}
  return pos==64&&b64(out,64)==text;
}
bool unsignedNumber(const std::string& s,uint64_t& value) {
  if(s.empty()||s.size()>19)return false;
  uint64_t n=0;
  for(char c:s){if(c<'0'||c>'9'||n>(uint64_t(INT64_MAX)-(c-'0'))/10)return false;n=n*10+(c-'0');}value=n;return true;
}
bool utcValid(const std::string& text) {
  if(text.size()!=27)return false;
  for(size_t i=0;i<text.size();++i){char expected=0;
    if(i==4||i==7)expected='-';
    if(i==10)expected='T';
    if(i==13||i==16)expected=':';
    if(i==19)expected='.';
    if(i==26)expected='Z';
    if(expected?text[i]!=expected:(text[i]<'0'||text[i]>'9'))return false;}
  const int year=std::stoi(text.substr(0,4)),month=std::stoi(text.substr(5,2)),day=std::stoi(text.substr(8,2));
  static const int days[]={31,28,31,30,31,30,31,31,30,31,30,31};
  if(year<2020||year>2037||month<1||month>12)return false;
  int maxDay=days[month-1]+(month==2&&year%4==0&&(year%100!=0||year%400==0));
  return day>=1&&day<=maxDay&&text.substr(11,2)<"24"&&text.substr(14,2)<"60"&&text.substr(17,2)<"60";
}
bool baseValid(const TelemetryRecord& r) {
  if(!uuidValid(r.id)||!uuidValid(r.farm)||!uuidValid(r.station)||!uuidValid(r.deployment)||!uuidValid(r.boot)||r.sequence>uint64_t(INT64_MAX)||r.tickMs>uint64_t(INT64_MAX))return false;
  const bool temp=r.metric=="air_temperature_c";
  if(!temp&&r.metric!="soil_moisture_pct"&&r.metric!="water_level_pct")return false;
  return r.milliValue>=(temp?-80000:0)&&r.milliValue<=100000&&(r.quality=="valid"||r.quality=="suspect");
}
void item(JsonObject object,const TelemetryRecord& r) {
  object["id"]=r.id;object["deployment_id"]=r.deployment;object["boot_id"]=r.boot;
  object["sample_seq"]=std::to_string(r.sequence);object["metric_code"]=r.metric;object["value"]=decimalValue(r.milliValue);
  object["measured_at"]=r.measuredAt;object["quality"]=r.quality;object["time_quality"]=r.timeQuality;object["signature"]=r.signature;
}
}
bool uuidValid(const std::string& s) {
  if(s.size()!=36)return false;
  for(size_t i=0;i<s.size();++i)
    if(i==8||i==13||i==18||i==23){if(s[i]!='-')return false;}else if(nibble(s[i])<0||(s[i]>='A'&&s[i]<='F'))return false;
  return true;
}
std::string normalizedUuid(std::string s){for(char& c:s)if(c>='A'&&c<='F')c+=32;return s;}
bool seedFromHex(const std::string& s,uint8_t seed[32]) {
  if(s.size()!=64)return false;
  uint8_t candidate[32];
  for(unsigned i=0;i<32;++i){int a=nibble(s[i*2]),b=nibble(s[i*2+1]);if(a<0||b<0)return false;candidate[i]=uint8_t(a*16+b);}
  for(unsigned i=0;i<32;++i)seed[i]=candidate[i];
  return true;
}
std::string hexBytes(const uint8_t* b,size_t n){const char* h="0123456789abcdef";std::string s;for(size_t i=0;i<n;++i){s+=h[b[i]>>4];s+=h[b[i]&15];}return s;}
bool Identity::valid()const{return hasKey&&uuidValid(farm)&&uuidValid(station)&&uuidValid(deployment);}
std::string decimalValue(int32_t n){char text[32];int64_t magnitude=n<0?-int64_t(n):n;std::snprintf(text,sizeof(text),"%s%ld.%03ld",n<0?"-":"",long(magnitude/1000),long(magnitude%1000));return text;}
std::string canonicalTelemetry(const TelemetryRecord& r) {
  if(!baseValid(r)||!utcValid(r.measuredAt)||(r.timeQuality!="synced"&&r.timeQuality!="estimated"))return "";
  JsonDocument d;d["boot_id"]=r.boot;d["deployment_id"]=r.deployment;d["farm_id"]=r.farm;d["id"]=r.id;d["measured_at"]=r.measuredAt;
  d["metric_code"]=r.metric;d["quality"]=r.quality;d["sample_seq"]=std::to_string(r.sequence);d["station_id"]=r.station;d["time_quality"]=r.timeQuality;d["value"]=decimalValue(r.milliValue);
  std::string out;serializeJson(d,out);return std::string("pasture-telemetry-v1\n")+out;
}
bool signRecord(TelemetryRecord& r,const Identity& identity) {
  if(r.ready||!identity.valid()||r.farm!=identity.farm||r.station!=identity.station)return false;
  const auto payload=canonicalTelemetry(r);if(payload.empty())return false;
  uint8_t pub[32],sig[64];Ed25519::derivePublicKey(pub,identity.seed);Ed25519::sign(sig,identity.seed,pub,payload.data(),payload.size());
  r.publicKey=hexBytes(pub,32);r.signature=b64(sig,64);r.ready=true;return true;
}
bool verifyRecord(const TelemetryRecord& r){uint8_t pub[32],sig[64];const auto data=canonicalTelemetry(r);return r.ready&&!data.empty()&&seedFromHex(r.publicKey,pub)&&unb64(r.signature,sig)&&Ed25519::verify(sig,pub,data.data(),data.size());}
std::string encodeRecord(const TelemetryRecord& r){JsonDocument d;item(d.to<JsonObject>(),r);d["farm_id"]=r.farm;d["station_id"]=r.station;d["tick_ms"]=std::to_string(r.tickMs);d["milli"]=r.milliValue;d["ready"]=r.ready;d["public_key"]=r.publicKey;d["format"]=1;std::string out;serializeJson(d,out);return out;}
bool decodeRecord(const std::string& s,TelemetryRecord& target){if(s.size()>2048)return false;JsonDocument d;if(deserializeJson(d,s)||d["format"].as<int>()!=1||!d["milli"].is<int32_t>()||!d["ready"].is<bool>())return false;
  TelemetryRecord r;r.id=d["id"].as<std::string>();r.farm=d["farm_id"].as<std::string>();r.station=d["station_id"].as<std::string>();r.deployment=d["deployment_id"].as<std::string>();r.boot=d["boot_id"].as<std::string>();r.metric=d["metric_code"].as<std::string>();r.quality=d["quality"].as<std::string>();r.milliValue=d["milli"];r.ready=d["ready"];
  if(!unsignedNumber(d["sample_seq"].as<std::string>(),r.sequence)||!unsignedNumber(d["tick_ms"].as<std::string>(),r.tickMs))return false;
  r.measuredAt=d["measured_at"].as<std::string>();r.timeQuality=d["time_quality"].as<std::string>();r.signature=d["signature"].as<std::string>();r.publicKey=d["public_key"].as<std::string>();
  if(!baseValid(r)||(r.ready&&!verifyRecord(r))||(!r.ready&&(!r.signature.empty()||!r.measuredAt.empty()||!r.timeQuality.empty())))return false;
  target=r;
  return true;
}
std::string wireRecord(const TelemetryRecord& r){if(!verifyRecord(r))return "";JsonDocument d;d["farm_id"]=r.farm;d["station_id"]=r.station;item(d["item"].to<JsonObject>(),r);std::string out;serializeJson(d,out);return out;}
bool BootTimeSource::anchor(const std::string& boot,uint64_t tick,uint64_t seconds,const std::string& quality,uint32_t microseconds){
  if(!uuidValid(boot)||tick>uint64_t(INT64_MAX)||seconds<1577836800||seconds>2145916799||microseconds>=1000000||(quality!="estimated"&&quality!="synced"))return false;
  boot_=boot;tick_=tick;utcMs_=seconds*1000+microseconds/1000;quality_=quality;return true;
}
bool BootTimeSource::resolve(const std::string& boot,uint64_t tick,std::string& utc,std::string& quality)const{
  if(boot_!=boot||boot_.empty()||tick>uint64_t(INT64_MAX))return false;
  const int64_t delta=int64_t(tick)-int64_t(tick_);if(delta<-int64_t(utcMs_)||delta>2145916799999LL-int64_t(utcMs_))return false;
  const int64_t ms=int64_t(utcMs_)+delta;if(ms<1577836800000LL)return false;
  const time_t seconds=static_cast<time_t>(ms/1000);const tm* parts=std::gmtime(&seconds);if(!parts)return false;
  char text[40];std::strftime(text,sizeof(text),"%Y-%m-%dT%H:%M:%S",parts);char fraction[16];std::snprintf(fraction,sizeof(fraction),".%03ld000Z",long(ms%1000));utc=std::string(text)+fraction;quality=quality_;return true;
}
bool captureRecord(const Reading& reading,const Identity& identity,const std::string& boot,uint64_t seq,uint64_t tick,const std::string& id,TelemetryRecord& target){
  if(!reading.valid()||!std::isfinite(reading.value)||!identity.valid())return false;
  TelemetryRecord r;r.id=id;r.farm=identity.farm;r.station=identity.station;r.deployment=identity.deployment;r.boot=boot;r.sequence=seq;r.tickMs=tick;r.metric=metricCode(reading.metric);
  if(reading.value<-80||reading.value>100)return false;
  r.milliValue=static_cast<int32_t>(std::round(double(reading.value)*1000.0));
  if(!baseValid(r))return false;
  target=r;return true;
}
bool TelemetryQueue::restore(){rows_.clear();slots_.clear();healthy_=false;error.clear();
  for(unsigned i=0;i<kQueueCapacity;++i){std::string text;const auto result=files_.read(i,text);if(result==FileRead::Missing)continue;TelemetryRecord r;
    if(result!=FileRead::Ok||!decodeRecord(text,r)){error="Помилка читання/цілісності буфера; запис не вилучено.";return false;}
    for(const auto& existing:rows_) {
      if(existing.id==r.id){error="Повтор UUID у сховищі.";return false;}
    }
    rows_.push_back(r);slots_.push_back(i);}
  healthy_=true;return true;
}
unsigned TelemetryQueue::size()const{return rows_.size();}
unsigned TelemetryQueue::pending()const{unsigned n=0;for(const auto& r:rows_)n+=!r.ready;return n;}
unsigned TelemetryQueue::blocked(const std::string& boot)const{unsigned n=0;for(const auto& r:rows_)n+=!r.ready&&r.boot!=boot;return n;}
bool TelemetryQueue::append(const TelemetryRecord& row){if(!healthy_){error="Сховище не готове.";return false;}if(size()>=kQueueCapacity){error="Буфер повний: новий запис відхилено, старі збережено.";return false;}
  TelemetryRecord validated;if(!decodeRecord(encodeRecord(row),validated)){error="Некоректний запис.";return false;}
  for(const auto& r:rows_)if(r.id==row.id){error="UUID вже існує.";return false;}
  unsigned slot=0;for(;slot<kQueueCapacity;++slot){bool used=false;for(unsigned s:slots_)used|=s==slot;if(!used)break;}
  if(!files_.replace(slot,encodeRecord(row))){error="Помилка запису; буфер не підтверджено.";return false;}rows_.push_back(row);slots_.push_back(slot);error.clear();return true;
}
bool TelemetryQueue::finalize(const TimeSource& clock,const Identity& identity){if(!healthy_)return false;
  for(size_t i=0;i<rows_.size();++i){if(rows_[i].ready)continue;TelemetryRecord r=rows_[i];if(!clock.resolve(r.boot,r.tickMs,r.measuredAt,r.timeQuality))continue;
    if(!signRecord(r,identity)){error="Не вдалося підписати запис.";return false;}
    if(!files_.replace(slots_[i],encodeRecord(r))){error="Не вдалося зберегти підпис; початковий запис збережено.";return false;}rows_[i]=r;}
  error.clear();return true;
}
bool TelemetryQueue::first(TelemetryRecord& target)const{for(const auto& r:rows_)if(r.ready){target=r;return true;}return false;}
std::vector<std::string> TelemetryQueue::readyIds()const {
  std::vector<std::string> ids;
  if(healthy_)for(const auto& row:rows_)if(row.ready)ids.push_back(row.id);
  return ids;
}
bool TelemetryQueue::getReady(const std::string& id,TelemetryRecord& target)const {
  if(healthy_)for(const auto& row:rows_)if(row.ready&&row.id==id){target=row;return true;}
  return false;
}
std::vector<TelemetryRecord> TelemetryQueue::ready(unsigned limit)const{
  std::vector<TelemetryRecord> result;
  if(!healthy_)return result;
  for(const auto& r:rows_) { if(r.ready)result.push_back(r); if(result.size()>=limit)break; }
  if(!limit)result.clear();
  return result;
}
bool TelemetryQueue::acknowledgeConfirmed(const std::string& id,const std::string& signature){if(!healthy_)return false;for(size_t i=0;i<rows_.size();++i)if(rows_[i].id==id&&rows_[i].ready&&rows_[i].signature==signature){if(!files_.remove(slots_[i])){error="Не вдалося вилучити підтверджений запис.";return false;}rows_.erase(rows_.begin()+i);slots_.erase(slots_.begin()+i);return true;}return false;}
}  // namespace pasture
