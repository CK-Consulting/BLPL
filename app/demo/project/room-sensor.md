# XIAO Room Sensor

A small carrier board for a Seeed Studio XIAO: temperature, humidity, pressure and light, reported over whatever radio the XIAO you plug in happens to have. The XIAO brings the USB-C connector, the regulator and the processor; this board brings the sensors, a button, an LED and two ways to add more.

This is the BLPL demo project. Everything on the board comes from the tables in this file: change a row, run the pipeline, and the schematic, the board and the fabrication files follow. The board's size, net classes and placement are in `project.yaml`.

## Block diagram

```mermaid
flowchart LR
    U1["U1<br/>XIAO ESP32-C3"]:::mcu
    U2["U2<br/>BME280<br/>temperature, humidity, pressure"]:::sensor
    U3["U3<br/>LTR-303ALS<br/>ambient light"]:::sensor
    J1{{"J1<br/>I2C expansion"}}:::connector
    J2{{"J2<br/>spare pins"}}:::connector
    D1["D1<br/>status LED"]:::passive
    SW1["SW1<br/>user button"]:::passive
    U1 <-->|"I2C"| U2
    U1 <-->|"I2C"| U3
    U1 <-->|"I2C"| J1
    U3 -->|"interrupt"| U1
    SW1 -->|"D1"| U1
    U1 -->|"D10"| D1
    U1 <-->|"D0, D3, D6, D7"| J2
```

## Design notes

- **Power.** The XIAO's own regulator supplies the 3.3 V rail from its USB-C connector. The parts on this board draw a few milliamps between them, so most of what the XIAO can spare is left for J1 and J2.
- **I2C.** The bus is on D4 and D5, the pins every XIAO uses for it. R2 and R3 are the only pull-ups; the two sensors have different addresses (0x76 and 0x29).
- **Strapping pins.** D8 and D9 choose the boot mode on the ESP32-C3, so nothing on this board connects to them.
- **Sensor placement.** U2 sits at the bottom edge, as far from the XIAO as the board allows, because the XIAO warms the copper around it.
- **Fitting.** The XIAO goes on pin headers or is soldered down by its edges. The footprint takes both. Its USB-C connector faces the top edge.

## Verified parts

| Ref | MPN | Manufacturer | Package | Symbol | Pin Count | Role | Notes |
|-----|-----|--------------|---------|--------|-----------|------|-------|
| U1 | 113991054 | Seeed Studio | Seeed_Studio_XIAO_Series:XIAO-ESP32-C3-DIP | Seeed_Studio_XIAO_Series:XIAO-Add-On | 14 | XIAO ESP32-C3 module | Any XIAO fits |
| U2 | BME280 | Bosch Sensortec | Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering | Sensor:BME280 | 8 | Temperature, humidity and pressure sensor | I2C address 0x76 |
| U3 | LTR-303ALS-01 | Lite-On | OptoDevice:Lite-On_LTR-303ALS-01 | Sensor_Optical:LTR-303ALS-01 | 6 | Ambient light sensor | I2C address 0x29 |
| J1 | SM04B-SRSS-TB | JST | Connector_JST:JST_SH_SM04B-SRSS-TB_1x04-1MP_P1.00mm_Horizontal | Connector_Generic_MountingPin:Conn_01x04_MountingPin | 5 | I2C expansion | Qwiic and STEMMA QT pinout |
| J2 | 61300611121 | Wurth Elektronik | Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical | Connector_Generic:Conn_01x06 | 6 | Spare pins and power | |
| SW1 | PTS810 SJM 250 SMTR LFS | C&K | Button_Switch_SMD:SW_SPST_PTS810 | Switch:SW_Push | 2 | User button | |
| D1 | LTST-C191KGKT | Lite-On | LED_SMD:LED_0603_1608Metric | Device:LED | 2 | Status LED, green | |
| R1 | RC0603FR-071KL | Yageo | Resistor_SMD:R_0603_1608Metric | Device:R | 2 | Status LED series resistor | 1k 1% |
| R2 | RC0603FR-074K7L | Yageo | Resistor_SMD:R_0603_1608Metric | Device:R | 2 | I2C data pull-up | 4.7k 1% |
| R3 | RC0603FR-074K7L | Yageo | Resistor_SMD:R_0603_1608Metric | Device:R | 2 | I2C clock pull-up | 4.7k 1% |
| R4 | RC0603FR-0710KL | Yageo | Resistor_SMD:R_0603_1608Metric | Device:R | 2 | Button pull-up | 10k 1% |
| R5 | RC0603FR-0710KL | Yageo | Resistor_SMD:R_0603_1608Metric | Device:R | 2 | Light interrupt pull-up | 10k 1% |
| C1 | CL21A106KAYNNNE | Samsung | Capacitor_SMD:C_0805_2012Metric | Device:C | 2 | Bulk supply | 10uF 25V X5R |
| C2 | CL10B104KB8NNNC | Samsung | Capacitor_SMD:C_0603_1608Metric | Device:C | 2 | U2 decoupling | 100nF 50V X7R |
| C3 | CL10B104KB8NNNC | Samsung | Capacitor_SMD:C_0603_1608Metric | Device:C | 2 | U3 decoupling | 100nF 50V X7R |
| C4 | CL10B104KB8NNNC | Samsung | Capacitor_SMD:C_0603_1608Metric | Device:C | 2 | Button debounce | 100nF 50V X7R |

## U1: XIAO ESP32-C3 pinout

| Pin | Signal | Function | Voltage |
|-----|--------|----------|---------|
| 1 | SPARE_D0 | D0, to J2 | 3.3 V |
| 2 | BUTTON | D1 | 3.3 V |
| 3 | LIGHT_INT | D2 | 3.3 V |
| 4 | SPARE_D3 | D3, to J2 | 3.3 V |
| 5 | I2C_SDA | D4 | 3.3 V |
| 6 | I2C_SCL | D5 | 3.3 V |
| 7 | SPARE_D6 | D6, to J2 | 3.3 V |
| 8 | SPARE_D7 | D7, to J2 | 3.3 V |
| 9 | NC_D8 | D8, boot strap, not used | 3.3 V |
| 10 | NC_D9 | D9, boot strap, not used | 3.3 V |
| 11 | LED_STATUS | D10 | 3.3 V |
| 12 | +3V3 | 3.3 V output | 3.3 V |
| 13 | GND | Ground | 0 V |
| 14 | NC_VBUS | USB 5 V, not used | 5 V |

## U2: BME280 pinout

| Pin | Signal | Function | Voltage |
|-----|--------|----------|---------|
| 1 | GND | Ground | 0 V |
| 2 | +3V3 | CSB, high selects I2C | 3.3 V |
| 3 | I2C_SDA | SDI, data | 3.3 V |
| 4 | I2C_SCL | SCK, clock | 3.3 V |
| 5 | GND | SDO, low selects address 0x76 | 0 V |
| 6 | +3V3 | Interface supply | 3.3 V |
| 7 | GND | Ground | 0 V |
| 8 | +3V3 | Supply | 3.3 V |

## U3: LTR-303ALS pinout

| Pin | Signal | Function | Voltage |
|-----|--------|----------|---------|
| 1 | +3V3 | Supply | 3.3 V |
| 2 | NC_U3 | Not connected inside the part | 0 V |
| 3 | GND | Ground | 0 V |
| 4 | I2C_SCL | Clock | 3.3 V |
| 5 | LIGHT_INT | Interrupt, active low | 3.3 V |
| 6 | I2C_SDA | Data | 3.3 V |

## J1: I2C expansion pinout

| Pin | Signal | Function | Voltage |
|-----|--------|----------|---------|
| 1 | GND | Ground | 0 V |
| 2 | +3V3 | Supply for the attached sensor | 3.3 V |
| 3 | I2C_SDA | Data | 3.3 V |
| 4 | I2C_SCL | Clock | 3.3 V |
| MP | GND | Mounting tabs | 0 V |

## J2: spare pins pinout

| Pin | Signal | Function | Voltage |
|-----|--------|----------|---------|
| 1 | +3V3 | Supply | 3.3 V |
| 2 | SPARE_D0 | D0 | 3.3 V |
| 3 | SPARE_D3 | D3 | 3.3 V |
| 4 | SPARE_D6 | D6 | 3.3 V |
| 5 | SPARE_D7 | D7 | 3.3 V |
| 6 | GND | Ground | 0 V |

## Connections

| Ref | Pin 1 | Pin 2 | Purpose |
|-----|-------|-------|---------|
| R1 | LED_STATUS | LED_STATUS_A | About 1.3 mA through D1 |
| R2 | +3V3 | I2C_SDA | Bus pull-up |
| R3 | +3V3 | I2C_SCL | Bus pull-up |
| R4 | +3V3 | BUTTON | High unless SW1 is pressed |
| R5 | +3V3 | LIGHT_INT | The interrupt output is open drain |
| D1 | GND | LED_STATUS_A | Pin 1 is the cathode |
| C1 | +3V3 | GND | |
| C2 | +3V3 | GND | |
| C3 | +3V3 | GND | |
| C4 | BUTTON | GND | |
| SW1 | BUTTON | GND | |
