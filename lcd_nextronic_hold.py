from main import I2CLCD, LCD_COLS, LCD_ROWS, LCD_ADDRESS

lcd = None

try:
    lcd = I2CLCD()

    lines = [
        "Mamdouh Radwan".center(LCD_COLS),
        "READY TO LEARN".center(LCD_COLS)
    ]

    if LCD_ROWS >= 4:
        lines += [
            "SENSOR & CODING".center(LCD_COLS),
            "WELCOME".center(LCD_COLS)
        ]

    lcd.show(lines)

    print("SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM LCD DISPLAY RUNNING")
    print(f"I2C Address: 0x{LCD_ADDRESS:02X}")
    input("Press ENTER to stop...")

except KeyboardInterrupt:
    print("\nStopped.")

except Exception as e:
    print("LCD ERROR:", e)

finally:
    if lcd is not None:
        lcd.close()
