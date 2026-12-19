"""Report cycles in PypeIt 3.0.0 ALFOSC coaddition masks."""
from pathlib import Path
import json

import click
import numpy as np
from astropy.io import fits


def mask_state(history):
    """Compare entire masks. Equal rejection counts alone do not imply convergence."""
    current = history[-1]
    for i in range(len(history)-2, -1, -1):
        if np.array_equal(history[i], current):
            period = len(history) - 1 - i
            return ('stable' if period == 1 else 'cycle'), period
    return 'limit', None


def prepare(waves, fluxes, ivars, masks, par):
    """Match the pinned engine's linear grid, smoothing, S/N weights and rescaling."""
    from pypeit.core import coadd
    from pypeit.core.wavecal import wvutils

    waves, fluxes, ivars = [[np.asarray(x, dtype=float) for x in group]
                            for group in (waves, fluxes, ivars)]
    edges, mid, _ = wvutils.get_wave_grid(waves=waves, gpms=masks, wave_method='linear')
    smooth = int(np.round(.1 * np.mean([np.count_nonzero(w > 1) for w in waves])))
    sn, weights = coadd.sn_weights(fluxes, ivars, masks, sn_smooth_npix=smooth,
                                   weight_method=par['weight_method'])
    scaled, variance_inv, _, _ = coadd.scale_spec_stack(
        edges, mid, waves, fluxes, ivars, masks, sn, weights,
        **{key: par[key] for key in ('ref_percentile', 'maxiter_scale', 'sigrej_scale',
                                     'scale_method', 'sn_min_polyscale', 'sn_min_medscale')})
    return edges, mid, waves, scaled, variance_inv, masks, weights


def replay(prepared, par, limit=20):
    """Trace stock rejection without producing a replacement spectrum."""
    from pypeit import utils
    from pypeit.core import coadd, pydl

    edges, mid, waves, flux, ivar, masks, weights = prepared
    wave, lengths = utils.explist_to_array(waves, pad_value=0.)
    values, _ = utils.explist_to_array(flux, pad_value=0.)
    inv, _ = utils.explist_to_array(ivar, pad_value=0.)
    initial, _ = utils.explist_to_array(masks, pad_value=False)

    def stack(mask):
        good = utils.array_to_explist(mask, nspec_list=lengths)
        return coadd.compute_stack(edges, waves, flux, ivar, good, weights)

    if limit < 1:
        raise ValueError('Expected a positive rejection limit')
    history = [initial.copy()]
    for _ in range(limit):
        current = history[-1]
        _, model, model_ivar, valid, _ = stack(current)
        native, native_ivar, good, _ = coadd.interp_spec(wave, mid, model, model_ivar, valid)
        errors, *_ = coadd.update_errors(values, inv, current, native, native_ivar,
                                         good, sn_clip=par['sn_clip'])
        new, _ = pydl.djs_reject(values, native, outmask=current.copy(), inmask=history[0],
                                  invvar=errors, lower=par['lower'], upper=par['upper'],
                                  maxrej=par['maxrej'], sticky=False)
        history.append(new.copy())
        state, period = mask_state(history)
        if period is not None:
            break

    if state == 'cycle':
        changing = np.any(np.array(history[-period:]) != history[-1], axis=0)
    else:
        changing = history[-1] != history[-2]

    def pixels(mask):
        return [dict(exposure=int(j+1), index=int(i), wave_A=float(wave[i, j]))
                for i, j in zip(*np.where(mask))]

    return dict(state=state, period=period, passes=len(history)-1,
                rejected_per_pass=[int((initial & ~m).sum()) for m in history[1:]],
                changing=pixels(changing), rejected_at_stop=pixels(initial & ~history[-1]))


def load(inputs):
    import pypeit
    from pypeit.coadd1d import CoAdd1D
    from pypeit.spectrographs.util import load_spectrograph

    if pypeit.__version__ != '3.0.0':
        raise ValueError('This rejection diagnostic requires PypeIt 3.0.0')
    files = [str(Path(p).resolve()) for p, _ in inputs]
    if len(set(files)) != len(files):
        raise ValueError('Duplicate inputs')
    headers = [fits.getheader(p) for p in files]
    attrs = ('PYP_SPEC', 'DISPNAME', 'BINNING', 'DECKER', 'TARGET')
    keys = {tuple(h[k] for k in attrs) for h in headers}
    if len(keys) != 1 or next(iter(keys))[:2] != ('not_alfosc', 'Grism_4'):
        raise ValueError('Expected one ALFOSC Grism 4 target and setup')
    spec = load_spectrograph('not_alfosc', pypeit_fits=True)
    obj = CoAdd1D.get_instance(files, [t for _, t in inputs], spectrograph=spec)
    obj.waves, obj.fluxes, obj.ivars, obj.gpms, obj.headers = obj.load()
    obj.gpm_exp, *arrays = obj.check_exposures()
    if not all(obj.gpm_exp):
        raise ValueError('At least one selected exposure was unusable')
    return obj, arrays


def audit(inputs):
    if not inputs:
        raise ValueError('Provide at least one exposure')
    obj, arrays = load(inputs)
    if len(inputs) == 1:
        return dict(state='single', passes=0)
    return replay(prepare(*arrays, obj.par), obj.par)


@click.command()
@click.option('--input', 'inputs', multiple=True, required=True,
              type=(click.Path(exists=True, dir_okay=False), str), help='Repeat FILE TRACE for each exposure.')
@click.option('--report', required=True, type=click.Path(path_type=Path, dir_okay=False))
def main(inputs, report):
    """Report exact rejection cycles and the affected input wavelengths."""
    if report.exists():
        raise click.UsageError('Use a new report path')
    try:
        result = audit(inputs)
        with report.open('x') as stream:
            json.dump(dict(inputs=inputs, stock=result), stream, indent=2, allow_nan=False)
        click.echo(result['state'])
    except (ValueError, KeyError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


if __name__ == '__main__':
    main()
