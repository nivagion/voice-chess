"""Hardware calibration shared by the application and calibration utility.

This module is deliberately data-only. Importing it never touches GPIO.
Pin numbers use BCM numbering and are preserved from the original calibration
script. The corresponding physical header pins are documented beside each
assignment so they are not confused with the Touch Display 2 power pins.
"""

SQUARE_SIZE_CM = 7.0
HORIZONTAL_STEPS_PER_SQUARE = 352
VERTICAL_STEPS_PER_SQUARE = 355

STEP_HIGH_TIME = 0.0017
# A 3 ms total step period slows both motors without changing distance calibration.
STEP_LOW_TIME = 0.0013
MOVE_SETTLE_TIME = 0.10
MAGNET_PICKUP_SETTLE_TIME = 0.05  # Seconds to hold still after energizing the magnet.

DIR1_PIN = 20  # Physical pin 38
STEP1_PIN = 21  # Physical pin 40
DIR2_PIN = 23  # Physical pin 16
STEP2_PIN = 24  # Physical pin 18
MAGNET_PIN = 17  # Physical pin 11

DIR1_START_STATE = False
STEP1_START_STATE = False
DIR2_START_STATE = False
STEP2_START_STATE = False
MAGNET_START_STATE = False
