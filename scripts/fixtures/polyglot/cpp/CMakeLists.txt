cmake_minimum_required(VERSION 3.21)
project(FixturePolyglot VERSION 1.2.3 LANGUAGES CXX)

include(CTest)

add_executable(fixture_fast fast.cpp)
add_executable(fixture_slow slow.cpp)
target_compile_features(fixture_fast PRIVATE cxx_std_17)
target_compile_features(fixture_slow PRIVATE cxx_std_17)

add_test(NAME fast COMMAND fixture_fast)
add_test(NAME slow COMMAND fixture_slow)
set_tests_properties(slow PROPERTIES LABELS Slow)
