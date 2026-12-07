/* OTP and finger-detect arithmetic against hardware-verified tables.
 *
 * Links drivers/goodixspi_fdt.c, the code the driver runs. Every expected
 * table below was programmed into the sensor by probe/fdt_otp.py and
 * produced correct finger-down and finger-up interrupts with zero spurious
 * events (phase12/fdt-otp.txt). The driver previously reused the down
 * transform for the up table and ignored OTP; finger-up never worked.
 *
 * Build: tools/build-tests.sh
 */

#include <glib.h>
#include <string.h>

#include "goodixspi_fdt.h"

static guint failures;

static void
check (gboolean ok, const char *what)
{
  g_print ("  %-52s %s\n", what, ok ? "ok" : "FAIL");
  if (!ok)
    failures++;
}

static gboolean
same (const guint16 *got, const guint16 *want)
{
  if (memcmp (got, want, GOODIXSPI_FDT_CHANNELS * sizeof (guint16)) == 0)
    return TRUE;
  for (guint i = 0; i < GOODIXSPI_FDT_CHANNELS; i++)
    g_print ("    ch%-2u got %04X want %04X%s\n", i, got[i], want[i],
             got[i] == want[i] ? "" : "  <--");
  return FALSE;
}

/* This unit's OTP, read over SPI. */
static const guint8 unit_otp[GOODIXSPI_OTP_LEN] = {
  0xCA, 0xA6, 0x26, 0x27, 0x50, 0x50, 0x15, 0x06, 0x22, 0x25, 0xA0, 0x2B,
  0x02, 0x04, 0x92, 0x1B, 0x84, 0x00, 0xB0, 0x6A, 0x0A, 0x39, 0xDA, 0x25,
  0x0A, 0x00, 0x00, 0x00, 0xC0, 0x6E, 0x61, 0x2F,
};

static void
test_otp (void)
{
  guint8 otp[GOODIXSPI_OTP_LEN];
  guint16 gain;
  guint8 fdtth;

  g_print ("OTP\n");
  check (goodixspi_otp_valid (unit_otp), "this unit's OTP passes the checksum");
  goodixspi_otp_derive (unit_otp, &gain, &fdtth);
  check (gain == 0x00E0 && fdtth == 0x39, "derives gain 0xE0, fdtth 0x39");

  memcpy (otp, unit_otp, sizeof otp);
  otp[0x05] ^= 0x01;
  check (!goodixspi_otp_valid (otp), "one flipped bit fails the checksum");

  memcpy (otp, unit_otp, sizeof otp);
  otp[0x17] ^= 0x01;
  goodixspi_otp_derive (otp, &gain, &fdtth);
  check (gain == 0 && fdtth == 0, "broken complement byte: no calibration");

  memset (otp, 0, sizeof otp);
  otp[0x00] = 0x5A;
  check (goodixspi_otp_valid (otp), "blank OTP is accepted, as the vendor does");
  goodixspi_otp_derive (otp, &gain, &fdtth);
  check (gain == 0 && fdtth == 0, "blank OTP carries no calibration");
}

static void
test_down (void)
{
  /* Clear-platen base scan with the 0x0082 = 0x3980 merge. */
  static const guint16 raw[] = {
    0x0114, 0x0117, 0x014B, 0x0151, 0x014D, 0x0156,
    0x0146, 0x014B, 0x012F, 0x013A, 0x0000, 0x0000,
  };
  static const guint16 want[] = {
    0x8A8A, 0x8B8B, 0xA5A5, 0xA8A8, 0xA6A6, 0xABAB,
    0xA3A3, 0xA5A5, 0x9700, 0x9D00, 0x0000, 0x0000,
  };
  guint16 got[GOODIXSPI_FDT_CHANNELS];

  g_print ("down transform\n");
  goodixspi_fdt_down_transform (raw, got);
  check (same (got, want), "clear-platen base -> armed down table");
}

static void
test_up (void)
{
  /* Milan_GetFdtUpReg after a finger-down: live 0xA2, 0x00C8 = 0x035A. */
  static const guint16 live[] = {
    0x00A4, 0x009A, 0x00ED, 0x00C8, 0x00A2, 0x00FE,
    0x00C2, 0x00E6, 0x00A9, 0x00C6, 0x0000, 0x0000,
  };
  static const guint16 live_want[] = {
    0x378B, 0x8686, 0x37AF, 0x9D9D, 0x8A8A, 0x37B8,
    0x9A9A, 0x37AC, 0x8D00, 0x9C00, 0x0000, 0x0000,
  };
  /* Milan_FDTUpBaseCalib after a capture: min of two scans, flags 0x03FF. */
  static const guint16 calib[] = {
    0x0095, 0x009D, 0x00C5, 0x00DA, 0x00A9, 0x00BF,
    0x00AC, 0x00B1, 0x00A0, 0x00B0, 0x0000, 0x0000,
  };
  static const guint16 calib_want[] = {
    0x8383, 0x8787, 0x9B9B, 0xA6A6, 0x8D8D, 0x9898,
    0x8F8F, 0x9191, 0x8900, 0x9100, 0x0000, 0x0000,
  };
  /* Worked example traced through the disassembly, touchflags 0: every
   * channel gets the coarse byte fdtth - 2 = 0x37. Channels 10/11 are zero
   * even though their raw input is not. */
  static const guint16 traced[] = {
    0x010E, 0x0109, 0x00EA, 0x00D6, 0x00DF, 0x00C7,
    0x00DD, 0x00CC, 0x00B4, 0x00BC, 0x0123, 0x0123,
  };
  static const guint16 traced_want[] = {
    0x37C0, 0x37BD, 0x37AE, 0x37A4, 0x37A8, 0x379C,
    0x37A7, 0x379F, 0x3793, 0x3797, 0x0000, 0x0000,
  };
  guint16 got[GOODIXSPI_FDT_CHANNELS];

  g_print ("up transform\n");
  goodixspi_fdt_up_transform (live, 0x39, 0x035A, got);
  check (same (got, live_want), "live read, partial touchflags");
  goodixspi_fdt_up_transform (calib, 0x39, 0x03FF, got);
  check (same (got, calib_want), "base calib, all touchflags set");
  goodixspi_fdt_up_transform (traced, 0x39, 0x0000, got);
  check (same (got, traced_want), "no touchflags: coarse byte everywhere");
}

int
main (void)
{
  test_otp ();
  test_down ();
  test_up ();

  if (failures)
    {
      g_print ("%u FAILED\n", failures);
      return 1;
    }
  g_print ("all passed\n");
  return 0;
}
