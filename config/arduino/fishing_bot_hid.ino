/*
 * Fishing Bot HID Firmware for Arduino Leonardo / Micro
 * ======================================================
 * Makes the Arduino appear as a USB keyboard + mouse.
 * Receives commands over Serial and translates them
 * to physical HID reports that games cannot detect.
 *
 * Upload this to an Arduino Leonardo or Micro
 * (must have ATmega32U4 for native USB HID support).
 *
 * Commands (send via Serial Monitor or Python script at 115200 baud):
 *   M <x> <y>        Move mouse to absolute screen coordinates
 *   CLICK <button>   Click mouse (left or right)
 *   KD <key>         Key down (hold)
 *   KU <key>         Key up (release)
 *   KP <key>         Key press and release
 *   PING             Responds "PONG"
 *
 * Key names: a-z, 0-9, f1-f12, up, down, left, right,
 *            space, enter, tab, esc, backspace
 */

#include <Keyboard.h>
#include <Mouse.h>

// Screen dimensions — UPDATE THESE to match your display
const int SCREEN_W = 1920;
const int SCREEN_H = 1080;

String inputBuffer = "";
bool inputComplete = false;

void setup() {
  Serial.begin(115200);
  Keyboard.begin();
  Mouse.begin();

  // Wait for serial to be ready
  delay(500);
  Serial.println("READY");
}

void loop() {
  // Read serial commands line by line
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (inputBuffer.length() > 0) {
        inputComplete = true;
      }
    } else {
      inputBuffer += c;
    }
  }

  if (inputComplete) {
    processCommand(inputBuffer);
    inputBuffer = "";
    inputComplete = false;
  }
}

void processCommand(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;

  // Parse command and arguments
  int space1 = cmd.indexOf(' ');
  String action = (space1 > 0) ? cmd.substring(0, space1) : cmd;
  action.toUpperCase();

  // --- PING ---
  if (action == "PING") {
    Serial.println("PONG");
    return;
  }

  // --- MOVE MOUSE ---
  if (action == "M") {
    int space2 = cmd.indexOf(' ', space1 + 1);
    if (space1 > 0 && space2 > space1) {
      int x = cmd.substring(space1 + 1, space2).toInt();
      int y = cmd.substring(space2 + 1).toInt();
      // Convert screen coords to absolute mouse coords (0-32767 range)
      // Arduino Mouse.move uses relative movement, so we calculate delta
      // from center, or use absolute positioning.
      // For simplicity, use a relative approach based on screen center.
      // Better: maintain current position and compute delta.
      static int curX = SCREEN_W / 2;
      static int curY = SCREEN_H / 2;
      int dx = x - curX;
      int dy = y - curY;
      curX = x;
      curY = y;

      // Arduino Mouse.move handles relative movement.
      // We need to move the full delta.
      Mouse.move(dx, dy, 0);
    }
    return;
  }

  // --- CLICK ---
  if (action == "CLICK") {
    String btn = (space1 > 0) ? cmd.substring(space1 + 1) : "left";
    btn.toLowerCase();
    btn.trim();
    if (btn == "left" || btn == "l") {
      Mouse.click(MOUSE_LEFT);
    } else if (btn == "right" || btn == "r") {
      Mouse.click(MOUSE_RIGHT);
    }
    return;
  }

  // --- KEY DOWN ---
  if (action == "KD") {
    String key = (space1 > 0) ? cmd.substring(space1 + 1) : "";
    key.toLowerCase();
    key.trim();
    pressKeyRaw(key, true);  // press only, no release
    return;
  }

  // --- KEY UP ---
  if (action == "KU") {
    String key = (space1 > 0) ? cmd.substring(space1 + 1) : "";
    key.toLowerCase();
    key.trim();
    releaseKeyRaw(key);
    return;
  }

  // --- KEY PRESS (down + up) ---
  if (action == "KP") {
    String key = (space1 > 0) ? cmd.substring(space1 + 1) : "";
    key.toLowerCase();
    key.trim();
    pressKeyRaw(key, false);
    return;
  }
}

// Map key string to Arduino Keyboard key code and send
void pressKeyRaw(String key, bool holdOnly) {
  char k = 0;
  int mod = 0;

  if (key.length() == 1) {
    k = key[0];
  } else if (key == "space") {
    k = ' ';
  } else if (key == "enter") {
    k = KEY_RETURN;
  } else if (key == "tab") {
    k = KEY_TAB;
  } else if (key == "esc") {
    k = KEY_ESC;
  } else if (key == "backspace") {
    k = KEY_BACKSPACE;
  } else if (key == "up") {
    k = KEY_UP_ARROW;
  } else if (key == "down") {
    k = KEY_DOWN_ARROW;
  } else if (key == "left") {
    k = KEY_LEFT_ARROW;
  } else if (key == "right") {
    k = KEY_RIGHT_ARROW;
  } else if (key == "f1")  k = KEY_F1;
  else if (key == "f2")  k = KEY_F2;
  else if (key == "f3")  k = KEY_F3;
  else if (key == "f4")  k = KEY_F4;
  else if (key == "f5")  k = KEY_F5;
  else if (key == "f6")  k = KEY_F6;
  else if (key == "f7")  k = KEY_F7;
  else if (key == "f8")  k = KEY_F8;
  else if (key == "f9")  k = KEY_F9;
  else if (key == "f10") k = KEY_F10;
  else if (key == "f11") k = KEY_F11;
  else if (key == "f12") k = KEY_F12;
  else {
    Serial.println("UNKNOWN_KEY:" + key);
    return;
  }

  if (k) {
    Keyboard.press(k);
    if (!holdOnly) {
      delay(30);
      Keyboard.release(k);
    }
  }
}

void releaseKeyRaw(String key) {
  char k = 0;

  if (key.length() == 1) {
    k = key[0];
  } else if (key == "space") {
    k = ' ';
  } else if (key == "enter") {
    k = KEY_RETURN;
  } else if (key == "tab") {
    k = KEY_TAB;
  } else if (key == "esc") {
    k = KEY_ESC;
  } else if (key == "backspace") {
    k = KEY_BACKSPACE;
  } else if (key == "up") {
    k = KEY_UP_ARROW;
  } else if (key == "down") {
    k = KEY_DOWN_ARROW;
  } else if (key == "left") {
    k = KEY_LEFT_ARROW;
  } else if (key == "right") {
    k = KEY_RIGHT_ARROW;
  } else if (key == "f1")  k = KEY_F1;
  else if (key == "f2")  k = KEY_F2;
  else if (key == "f3")  k = KEY_F3;
  else if (key == "f4")  k = KEY_F4;
  else if (key == "f5")  k = KEY_F5;
  else if (key == "f6")  k = KEY_F6;
  else if (key == "f7")  k = KEY_F7;
  else if (key == "f8")  k = KEY_F8;
  else if (key == "f9")  k = KEY_F9;
  else if (key == "f10") k = KEY_F10;
  else if (key == "f11") k = KEY_F11;
  else if (key == "f12") k = KEY_F12;
  else {
    return;
  }

  if (k) {
    Keyboard.release(k);
  }
}
