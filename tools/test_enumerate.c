/* Enumerate devices exactly as fprintd does at startup.
 *
 * This exists because a driver class that is wrong in the right way takes
 * down the entire daemon, not just its own device: leaving dev_class->features
 * unset made fp_device_constructed() abort inside fp_context_enumerate(), so
 * fprintd refused to start at all and no fingerprint reader on the machine
 * worked. FpImageDevice had been setting features for us, and the conversion
 * to a plain FpDevice dropped it.
 *
 * The driver compiled, linked, passed its unit tests and produced a valid
 * package. Only constructing the device catches this, so construct it. */
#include <fprint.h>
#include <stdio.h>
int main (void) {
  g_autoptr(FpContext) ctx = fp_context_new ();
  GPtrArray *devs;
  fp_context_enumerate (ctx);
  devs = fp_context_get_devices (ctx);
  g_print ("enumerate survived; %u device(s)\n", devs ? devs->len : 0);
  if (!devs || devs->len == 0) {
    g_printerr ("no device found - is the sensor bound to spidev?\n");
    return 1;
  }
  for (guint i = 0; devs && i < devs->len; i++) {
    FpDevice *d = g_ptr_array_index (devs, i);
    g_print ("  %s | %s | features 0x%x | enroll stages %d\n",
             fp_device_get_driver (d), fp_device_get_name (d),
             fp_device_get_features (d), fp_device_get_nr_enroll_stages (d));
  }
  for (guint i = 0; devs && i < devs->len; i++) {
    FpDevice *d = g_ptr_array_index (devs, i);
    if (g_strcmp0 (fp_device_get_driver (d), "goodixspi") != 0)
      continue;
    if (fp_device_get_features (d) == FP_DEVICE_FEATURE_NONE) {
      g_printerr ("FAIL: features unset; fprintd would abort on startup\n");
      return 1;
    }
    if (!(fp_device_get_features (d) & FP_DEVICE_FEATURE_VERIFY)) {
      g_printerr ("FAIL: device cannot verify\n");
      return 1;
    }
    g_print ("goodixspi looks constructible\n");
    return 0;
  }
  g_printerr ("FAIL: goodixspi not enumerated\n");
  return 1;
}
