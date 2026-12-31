"""Canonical seven-file source project exchanged with an offline UID 1000 guest."""


def prefix(system, options):
    project = f"nixith-source-project-1\t{system}\n".encode("ascii")
    return (f"nixith-source-export-1\t{system}\nproject\t{len(project)}\n".encode("ascii") + project
            + f"options.nith\t{len(options)}\n".encode("ascii") + options)


def render(system, options, profile, available, selected, index, recipe):
    fields = (("profile.nith", profile), ("catalog.lock", available), ("nit.lock", selected),
              ("index.tsv", index), ("recipe.tsv", recipe))
    return prefix(system, options) + b"".join(
        f"{name}\t{len(value)}\n".encode("ascii") + value for name, value in fields)
