# Only the index producer needs Nix. Evaluating .outPath does not build it.
let
  pin = builtins.fromJSON (builtins.readFile ../nixpkgs.json);
  source = builtins.fetchTarball {
    name = "source";
    url = "https://github.com/NixOS/nixpkgs/archive/${pin.rev}.tar.gz";
    inherit (pin) sha256;
  };
  systems = [ "aarch64-linux" "x86_64-linux" ];
  names = [ "busybox" "fd" "hello" "jq" "ripgrep" "tree" ];
  fields = builtins.concatStringsSep "\t";
  rows = builtins.concatMap (system:
    let
      pkgs = import source { inherit system; config = {}; overlays = []; };
    in map (name:
      let package = pkgs.${name};
      in assert package.system == system;
        fields [ system name package.version package.outPath ]
    ) names
  ) systems;
  header = fields [ "nit-index-v1" pin.rev (toString (builtins.length rows)) ];
in builtins.concatStringsSep "\n" ([ header ] ++ rows) + "\n"
