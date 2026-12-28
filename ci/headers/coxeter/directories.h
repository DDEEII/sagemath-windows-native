/*
  This is directories.h

  Coxeter version 3.0  Copyright (C) 2002 Fokko du Cloux
  Coxeter version 3.1  Copyright (C) 2015 Travis Scrimshaw
  See file main.cpp for full copyright notice
*/

#ifndef DIRECTORIES_H  /* guard against multiple inclusions */
#define DIRECTORIES_H

/*
  This file tells where the directories can be found which contain some
  auxiliary files used by the program. The following directories are defined :

    - COXMATRIX_DIR : contains the files for predefined Coxeter matrices;
      these are the files that are loaded through the "X" group type.

    - HEADER_DIR : contains headers for the output to files done by some
      of the commands.

    - MESSAGE_DIR : contains the text of various error and warning messages.
      This is used mostly by the help facility, and also in some of the
      error handling.
*/

#include <string>
#include <cstdlib>
namespace directories {
  inline std::string sage_root() {
    const char* root = std::getenv("SAGE_LOCAL");
    if (!root || !*root) root = std::getenv("SAGE_ROOT");
    return root && *root ? root : ".";
  }
  const std::string COXMATRIX_DIR_PATH = sage_root() + "/coxeter/coxeter_matrices";
  const std::string HEADER_DIR_PATH = sage_root() + "/coxeter/headers";
  const std::string MESSAGE_DIR_PATH = sage_root() + "/coxeter/messages";
  const char* const COXMATRIX_DIR = COXMATRIX_DIR_PATH.c_str();
  const char* const HEADER_DIR = HEADER_DIR_PATH.c_str();
  const char* const MESSAGE_DIR = MESSAGE_DIR_PATH.c_str();
};

#endif
