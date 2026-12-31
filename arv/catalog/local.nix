# The launcher derives source from the repository pin. Both arguments are data.
{ source, namesJSON }:
let
  names = builtins.fromJSON namesJSON;
  systems = [ "aarch64-linux" "x86_64-linux" ];
  rows = system:
    let
      pkgs = import (builtins.toPath source) {
        inherit system;
        config = {};
        overlays = [];
      };
      row = name:
        let package = builtins.getAttr name pkgs;
        in assert pkgs.lib.isDerivation package && package.system == system;
          [ system name package.version package.outPath ];
    in map row names;
in { index = builtins.concatMap rows systems; }
