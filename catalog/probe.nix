# Only force fields needed by nit. Never evaluate an entire package or package set.
{ source, namesJSON }:
let
  names = builtins.fromJSON namesJSON;
  probe = system:
    let
      pkgs = import (builtins.toPath source) {
        inherit system;
        config = {};
        overlays = [];
      };
      row = name:
        let
          reject = status: [ system name status null null ];
          package = builtins.getAttr name pkgs;
          fields =
            if !(pkgs.lib.isDerivation package) then reject "not-package"
            else if (package.system or null) != system
              || !(builtins.isString (package.version or null))
              || !(builtins.isString (package.outPath or null))
            then reject "unsupported"
            else [ system name "evaluated" package.version package.outPath ];
          attempt = builtins.tryEval (builtins.deepSeq fields fields);
        # Loading the pinned package set itself must succeed outside tryEval.
        in if !(builtins.hasAttr name pkgs) then reject "missing"
           else if attempt.success then attempt.value
           else reject "unavailable";
    in map row names;
in { rows = builtins.concatMap probe [ "aarch64-linux" "x86_64-linux" ]; }
