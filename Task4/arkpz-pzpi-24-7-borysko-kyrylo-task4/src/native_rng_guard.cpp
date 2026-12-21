// Тільки host-тести: бібліотечний Arduino RNG недоступний. Ми перевіряємо
// підпис фіксованим тестовим seed, а будь-яку спробу генерації ключа зупиняємо.
#ifndef ARDUINO
#include <RNG.h>
#include <cstdlib>
RNGClass::RNGClass() {}
RNGClass::~RNGClass() {}
void RNGClass::rand(uint8_t*, size_t) { std::abort(); }
RNGClass RNG;
#endif
