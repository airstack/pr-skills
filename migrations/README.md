# Upgrade index

Find your installed version. Follow only that row.

| From | Do this |
|---|---|
| **v0.8.5** | Follow the [upgrade from 0.8 to 0.10](v0.10.0/README.md). |
| **Earlier 0.8, or older** | First update to v0.8.5 with the [v0.8.5 upgrade index](https://github.com/airstack/pr-skills/blob/v0.8.5/migrations/README.md). It links the older steps at their own tags. Then follow the row above. |
| **v0.9.0-rc.\*** | There is no upgrade path. These candidates were abandoned. Stop the fleet, archive the old files, remove them and [install 0.10](../guides/install.md) as new. |
| **v0.10.x** | Follow [Upgrade](../guides/install.md#upgrade) in the install guide. |
| **Nothing installed** | Follow the [install guide](../guides/install.md). |

The updater in 0.8 cannot install 0.10. It prints `TRANSITION|required|v0.10.0|…` and `REFUSED|…`, and changes no
files. Never install from `main` or from a candidate tag.
