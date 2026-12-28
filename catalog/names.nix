# Enumerate attributes without forcing their values or testing buildability.
{ source, system }:
let
  pkgs = import (builtins.toPath source) {
    inherit system;
    config = {};
    overlays = [];
  };
in { names = builtins.attrNames pkgs; }
