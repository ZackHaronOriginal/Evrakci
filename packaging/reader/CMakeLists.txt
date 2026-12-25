# Built against the same static Tesseract as tesseract.exe (see windows-installer.yml).
cmake_minimum_required(VERSION 3.20)
project(evrakci-reader LANGUAGES CXX)
if(MSVC)  # the static C runtime, like the libraries
  set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded")
endif()
find_package(Tesseract CONFIG REQUIRED)
add_executable(evrakci-reader reader.cpp)
target_compile_definitions(evrakci-reader PRIVATE _WIN32_WINNT=0x0A00 NOMINMAX WIN32_LEAN_AND_MEAN)
target_compile_features(evrakci-reader PRIVATE cxx_std_17)
target_include_directories(evrakci-reader PRIVATE ${Tesseract_INCLUDE_DIRS})
target_link_libraries(evrakci-reader PRIVATE Tesseract::libtesseract)
