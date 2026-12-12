/**
 * @file Constants for the Congress map: the reps API base URL, state capitals,
 * district counts, state name/abbreviation maps and party and state colours.
 */
export const REPS_API = "https://e7hb257lv6.execute-api.us-east-2.amazonaws.com/prod";
export { TOXICITY_ADMIN_EMAIL } from "../../libs/toxicityAdmin";

export const CAPITALS = {
  AL:[32.36,-86.28],AK:[58.30,-134.42],AZ:[33.45,-112.07],AR:[34.74,-92.33],CA:[38.56,-121.47],
  CO:[39.74,-104.98],CT:[41.77,-72.68],DE:[39.16,-75.53],FL:[30.45,-84.27],GA:[33.76,-84.39],
  HI:[21.31,-157.83],ID:[43.61,-116.24],IL:[39.78,-89.65],IN:[39.79,-86.15],IA:[41.59,-93.62],
  KS:[39.04,-95.69],KY:[38.20,-84.86],LA:[30.46,-91.14],ME:[44.32,-69.77],MD:[38.97,-76.50],
  MA:[42.24,-71.03],MI:[42.73,-84.55],MN:[44.95,-93.09],MS:[32.32,-90.21],MO:[38.57,-92.19],
  MT:[46.60,-112.03],NE:[40.81,-96.68],NV:[39.16,-119.75],NH:[43.22,-71.55],NJ:[40.22,-74.76],
  NM:[35.67,-105.96],NY:[42.66,-73.78],NC:[35.77,-78.64],ND:[46.81,-100.78],OH:[39.96,-83.00],
  OK:[35.48,-97.53],OR:[44.93,-123.03],PA:[40.27,-76.88],RI:[41.82,-71.42],SC:[34.00,-81.04],
  SD:[44.37,-100.34],TN:[36.17,-86.78],TX:[30.27,-97.75],UT:[40.75,-111.89],VT:[44.27,-72.57],
  VA:[37.54,-77.46],WA:[47.04,-122.89],WV:[38.35,-81.63],WI:[43.07,-89.38],WY:[41.15,-104.80]
};

export const DISTRICTS = {
  "AL-1":[31.0,-87.8],"AL-2":[31.9,-86.3],"AL-3":[32.8,-85.5],"AL-4":[34.0,-86.8],"AL-5":[34.7,-86.6],"AL-6":[33.4,-86.8],"AL-7":[32.7,-87.8],
  "AK-1":[64.2,-153.0],
  "AZ-1":[34.5,-111.0],"AZ-2":[32.2,-110.9],"AZ-3":[33.4,-112.3],"AZ-4":[33.5,-112.0],"AZ-5":[33.4,-111.7],"AZ-6":[33.6,-111.9],"AZ-7":[33.3,-112.1],"AZ-8":[33.6,-112.4],"AZ-9":[33.3,-111.9],
  "AR-1":[35.5,-91.0],"AR-2":[34.7,-92.3],"AR-3":[36.1,-94.2],"AR-4":[33.6,-92.5],
  "CA-1":[40.5,-122.5],"CA-2":[38.5,-122.8],"CA-3":[38.7,-121.3],"CA-4":[38.9,-120.5],"CA-5":[38.3,-121.4],"CA-6":[38.5,-121.5],"CA-7":[38.3,-121.3],"CA-8":[34.1,-116.4],"CA-9":[37.7,-121.1],"CA-10":[37.5,-121.0],"CA-11":[37.8,-122.1],"CA-12":[37.8,-122.4],"CA-13":[37.5,-121.9],"CA-14":[37.5,-122.2],"CA-15":[37.4,-121.9],"CA-16":[36.7,-120.0],"CA-17":[37.4,-122.0],"CA-18":[37.3,-122.0],"CA-19":[36.6,-121.6],"CA-20":[35.4,-119.0],"CA-21":[36.4,-119.7],"CA-22":[36.2,-119.3],"CA-23":[35.4,-118.5],"CA-24":[34.9,-120.4],"CA-25":[34.4,-118.5],"CA-26":[34.2,-119.2],"CA-27":[34.1,-118.0],"CA-28":[34.1,-118.3],"CA-29":[34.1,-118.2],"CA-30":[34.1,-118.4],"CA-31":[34.1,-117.3],"CA-32":[34.0,-118.1],"CA-33":[33.9,-118.4],"CA-34":[34.0,-118.2],"CA-35":[33.9,-117.9],"CA-36":[33.8,-118.3],"CA-37":[33.9,-118.3],"CA-38":[33.8,-118.0],"CA-39":[33.9,-117.8],"CA-40":[33.7,-117.8],"CA-41":[33.7,-116.3],"CA-42":[33.8,-117.4],"CA-43":[33.8,-118.2],"CA-44":[33.8,-118.2],"CA-45":[33.6,-117.7],"CA-46":[33.7,-117.9],"CA-47":[33.7,-118.0],"CA-48":[33.6,-117.7],"CA-49":[33.1,-117.2],"CA-50":[32.8,-116.9],"CA-51":[32.7,-117.1],"CA-52":[32.8,-117.2],
  "CO-1":[39.7,-104.9],"CO-2":[39.9,-105.5],"CO-3":[38.5,-107.5],"CO-4":[39.5,-103.5],"CO-5":[38.8,-104.8],"CO-6":[39.6,-104.8],"CO-7":[39.7,-105.1],"CO-8":[40.4,-104.9],
  "CT-1":[41.8,-72.7],"CT-2":[41.6,-72.0],"CT-3":[41.3,-72.9],"CT-4":[41.1,-73.4],"CT-5":[41.6,-73.1],
  "DE-1":[39.0,-75.5],
  "FL-1":[30.5,-87.2],"FL-2":[30.2,-84.3],"FL-3":[29.7,-82.3],"FL-4":[30.3,-81.6],"FL-5":[30.4,-81.7],"FL-6":[29.2,-81.1],"FL-7":[28.6,-81.4],"FL-8":[28.1,-80.6],"FL-9":[28.4,-81.5],"FL-10":[28.5,-81.4],"FL-11":[28.9,-82.4],"FL-12":[28.2,-82.4],"FL-13":[27.9,-82.7],"FL-14":[27.9,-82.4],"FL-15":[27.8,-81.9],"FL-16":[27.4,-82.4],"FL-17":[26.5,-81.0],"FL-18":[27.1,-80.2],"FL-19":[26.4,-81.8],"FL-20":[26.2,-80.2],"FL-21":[26.4,-80.1],"FL-22":[26.4,-80.1],"FL-23":[25.9,-80.2],"FL-24":[25.9,-80.3],"FL-25":[25.6,-80.5],"FL-26":[25.5,-80.6],"FL-27":[25.8,-80.2],"FL-28":[28.0,-82.5],
  "GA-1":[31.5,-82.0],"GA-2":[31.5,-84.2],"GA-3":[33.0,-84.8],"GA-4":[33.8,-84.2],"GA-5":[33.7,-84.4],"GA-6":[34.0,-84.4],"GA-7":[34.1,-84.0],"GA-8":[32.5,-83.5],"GA-9":[34.7,-83.8],"GA-10":[33.5,-83.0],"GA-11":[34.0,-84.8],"GA-12":[33.0,-82.0],"GA-13":[33.4,-84.6],"GA-14":[34.5,-85.2],
  "HI-1":[21.3,-157.8],"HI-2":[20.5,-156.5],
  "ID-1":[44.0,-116.5],"ID-2":[43.5,-112.5],
  "IL-1":[41.7,-87.6],"IL-2":[41.5,-87.6],"IL-3":[41.8,-87.8],"IL-4":[41.9,-87.7],"IL-5":[41.9,-87.7],"IL-6":[41.9,-88.0],"IL-7":[41.9,-87.7],"IL-8":[42.1,-88.1],"IL-9":[42.1,-87.7],"IL-10":[42.2,-87.9],"IL-11":[41.5,-88.2],"IL-12":[38.5,-89.5],"IL-13":[40.0,-89.0],"IL-14":[41.8,-88.4],"IL-15":[40.0,-88.5],"IL-16":[42.0,-89.5],"IL-17":[41.5,-90.5],
  "IN-1":[41.5,-87.3],"IN-2":[41.5,-86.5],"IN-3":[41.0,-85.5],"IN-4":[40.5,-86.9],"IN-5":[40.0,-86.1],"IN-6":[39.5,-85.5],"IN-7":[39.8,-86.2],"IN-8":[38.5,-87.3],"IN-9":[39.0,-85.8],
  "IA-1":[42.0,-91.5],"IA-2":[42.5,-93.0],"IA-3":[41.5,-93.5],"IA-4":[42.5,-95.0],
  "KS-1":[38.5,-99.5],"KS-2":[39.0,-95.7],"KS-3":[38.9,-94.7],"KS-4":[37.7,-97.3],
  "KY-1":[37.0,-88.0],"KY-2":[37.3,-86.5],"KY-3":[38.2,-85.7],"KY-4":[38.9,-84.8],"KY-5":[37.2,-83.0],"KY-6":[38.0,-84.5],
  "LA-1":[29.9,-90.1],"LA-2":[30.0,-90.5],"LA-3":[29.8,-91.5],"LA-4":[31.5,-93.0],"LA-5":[31.8,-91.8],"LA-6":[30.5,-90.8],
  "ME-1":[43.5,-70.5],"ME-2":[45.5,-69.5],
  "MD-1":[39.0,-76.0],"MD-2":[39.3,-76.5],"MD-3":[39.1,-76.8],"MD-4":[38.9,-76.9],"MD-5":[38.6,-76.7],"MD-6":[39.5,-77.5],"MD-7":[39.3,-76.7],"MD-8":[39.1,-77.2],
  "MA-1":[42.3,-72.6],"MA-2":[42.4,-72.0],"MA-3":[42.5,-71.5],"MA-4":[42.0,-71.2],"MA-5":[42.5,-71.2],"MA-6":[42.6,-70.9],"MA-7":[42.4,-71.1],"MA-8":[42.2,-71.0],"MA-9":[41.9,-70.7],
  "MI-1":[46.5,-86.0],"MI-2":[43.5,-86.0],"MI-3":[42.9,-85.7],"MI-4":[44.0,-85.0],"MI-5":[43.0,-83.7],"MI-6":[42.2,-86.0],"MI-7":[42.2,-84.5],"MI-8":[42.7,-84.5],"MI-9":[42.5,-83.0],"MI-10":[43.0,-82.8],"MI-11":[42.5,-83.5],"MI-12":[42.3,-83.2],"MI-13":[42.4,-83.1],
  "MN-1":[43.9,-93.0],"MN-2":[44.8,-93.4],"MN-3":[44.9,-93.5],"MN-4":[44.9,-93.1],"MN-5":[44.9,-93.2],"MN-6":[45.5,-93.8],"MN-7":[46.5,-96.0],"MN-8":[47.5,-93.0],
  "MS-1":[34.5,-89.0],"MS-2":[32.5,-90.5],"MS-3":[32.5,-89.0],"MS-4":[31.0,-89.5],
  "MO-1":[38.6,-90.2],"MO-2":[38.7,-90.5],"MO-3":[38.5,-90.4],"MO-4":[38.5,-93.5],"MO-5":[39.0,-94.5],"MO-6":[39.8,-94.8],"MO-7":[37.2,-93.5],"MO-8":[37.0,-91.5],
  "MT-1":[47.5,-111.0],"MT-2":[46.5,-106.0],
  "NE-1":[41.2,-96.5],"NE-2":[41.2,-96.0],"NE-3":[41.5,-100.0],
  "NV-1":[36.2,-115.2],"NV-2":[40.5,-117.0],"NV-3":[36.0,-115.1],"NV-4":[36.5,-115.3],
  "NH-1":[43.5,-71.5],"NH-2":[43.2,-72.0],
  "NJ-1":[39.8,-75.1],"NJ-2":[39.5,-74.8],"NJ-3":[40.0,-74.6],"NJ-4":[40.2,-74.7],"NJ-5":[41.0,-74.4],"NJ-6":[40.4,-74.3],"NJ-7":[40.6,-74.5],"NJ-8":[40.7,-74.1],"NJ-9":[40.9,-74.0],"NJ-10":[40.7,-74.2],"NJ-11":[40.8,-74.3],"NJ-12":[40.3,-74.6],
  "NM-1":[35.1,-106.6],"NM-2":[32.5,-106.0],"NM-3":[36.5,-106.0],
  "NY-1":[40.9,-72.7],"NY-2":[40.7,-73.4],"NY-3":[40.7,-73.6],"NY-4":[40.6,-73.6],"NY-5":[40.7,-73.8],"NY-6":[40.7,-73.8],"NY-7":[40.7,-74.0],"NY-8":[40.6,-73.9],"NY-9":[40.6,-74.0],"NY-10":[40.7,-74.0],"NY-11":[40.6,-74.1],"NY-12":[40.7,-74.0],"NY-13":[40.8,-73.9],"NY-14":[40.7,-73.9],"NY-15":[40.8,-73.9],"NY-16":[41.0,-73.8],"NY-17":[41.1,-74.0],"NY-18":[41.5,-74.2],"NY-19":[42.3,-74.5],"NY-20":[42.7,-73.8],"NY-21":[44.5,-74.5],"NY-22":[43.0,-75.5],"NY-23":[42.5,-77.0],"NY-24":[43.5,-76.5],"NY-25":[43.2,-77.6],"NY-26":[43.0,-78.8],
  "NC-1":[36.0,-77.5],"NC-2":[35.8,-78.6],"NC-3":[35.3,-77.5],"NC-4":[35.9,-79.0],"NC-5":[36.2,-80.8],"NC-6":[36.0,-79.8],"NC-7":[34.7,-78.5],"NC-8":[35.2,-80.3],"NC-9":[35.2,-80.9],"NC-10":[35.5,-81.3],"NC-11":[35.5,-82.8],"NC-12":[35.2,-80.8],"NC-13":[35.8,-78.8],"NC-14":[35.7,-78.7],
  "ND-1":[47.5,-100.5],
  "OH-1":[39.1,-84.5],"OH-2":[39.1,-84.1],"OH-3":[40.0,-82.9],"OH-4":[40.7,-83.1],"OH-5":[41.4,-84.0],"OH-6":[39.5,-82.0],"OH-7":[40.8,-81.4],"OH-8":[39.7,-84.5],"OH-9":[41.5,-83.5],"OH-10":[40.1,-83.5],"OH-11":[41.4,-81.7],"OH-12":[40.1,-82.5],"OH-13":[41.1,-81.5],"OH-14":[41.5,-81.2],"OH-15":[40.0,-83.0],
  "OK-1":[36.1,-95.9],"OK-2":[35.0,-95.0],"OK-3":[36.5,-99.0],"OK-4":[35.0,-97.5],"OK-5":[35.5,-97.5],
  "OR-1":[45.5,-122.7],"OR-2":[43.5,-120.5],"OR-3":[45.5,-122.6],"OR-4":[44.0,-123.0],"OR-5":[45.0,-122.8],"OR-6":[45.2,-122.9],
  "PA-1":[40.0,-75.1],"PA-2":[40.0,-75.2],"PA-3":[40.4,-79.9],"PA-4":[40.6,-80.0],"PA-5":[41.0,-77.5],"PA-6":[40.1,-75.8],"PA-7":[39.9,-75.3],"PA-8":[40.2,-75.1],"PA-9":[40.3,-78.5],"PA-10":[41.2,-76.5],"PA-11":[41.5,-75.7],"PA-12":[40.5,-79.0],"PA-13":[40.2,-75.2],"PA-14":[40.4,-79.5],"PA-15":[41.0,-77.0],"PA-16":[41.5,-80.0],"PA-17":[40.3,-76.9],
  "RI-1":[41.8,-71.4],"RI-2":[41.7,-71.5],
  "SC-1":[32.8,-80.0],"SC-2":[33.8,-81.2],"SC-3":[34.2,-82.4],"SC-4":[34.9,-82.2],"SC-5":[34.6,-80.9],"SC-6":[33.2,-80.6],"SC-7":[34.0,-79.1],
  "SD-1":[44.4,-100.3],
  "TN-1":[36.3,-82.4],"TN-2":[36.0,-83.9],"TN-3":[35.5,-85.3],"TN-4":[35.8,-86.4],"TN-5":[36.2,-86.8],"TN-6":[36.3,-86.1],"TN-7":[35.5,-88.5],"TN-8":[35.9,-89.0],"TN-9":[35.1,-90.0],
  "TX-1":[32.5,-94.5],"TX-2":[30.0,-95.5],"TX-3":[33.2,-96.7],"TX-4":[33.5,-95.5],"TX-5":[32.7,-96.4],"TX-6":[32.6,-97.2],"TX-7":[29.8,-95.5],"TX-8":[30.3,-95.5],"TX-9":[29.6,-95.3],"TX-10":[29.9,-96.3],"TX-11":[31.5,-99.8],"TX-12":[32.8,-97.4],"TX-13":[34.5,-101.5],"TX-14":[29.4,-95.0],"TX-15":[26.5,-98.0],"TX-16":[31.8,-106.4],"TX-17":[31.5,-97.1],"TX-18":[29.8,-95.4],"TX-19":[31.8,-101.9],"TX-20":[29.4,-98.5],"TX-21":[30.3,-98.5],"TX-22":[29.6,-95.7],"TX-23":[29.0,-101.0],"TX-24":[32.9,-97.0],"TX-25":[30.5,-97.7],"TX-26":[33.1,-97.2],"TX-27":[28.0,-97.5],"TX-28":[28.5,-99.5],"TX-29":[29.8,-95.3],"TX-30":[32.8,-96.8],"TX-31":[30.7,-97.5],"TX-32":[32.9,-96.8],"TX-33":[32.7,-97.3],"TX-34":[26.2,-97.7],"TX-35":[30.2,-97.8],"TX-36":[29.9,-94.8],"TX-37":[30.3,-97.7],"TX-38":[29.7,-95.6],
  "UT-1":[41.5,-112.0],"UT-2":[40.7,-111.9],"UT-3":[39.5,-111.5],"UT-4":[40.0,-111.8],
  "VT-1":[44.0,-72.7],
  "VA-1":[38.0,-77.5],"VA-2":[36.9,-76.3],"VA-3":[37.3,-76.8],"VA-4":[37.3,-77.5],"VA-5":[37.5,-78.8],"VA-6":[37.8,-79.8],"VA-7":[37.7,-77.5],"VA-8":[38.9,-77.1],"VA-9":[37.0,-81.5],"VA-10":[39.0,-77.5],"VA-11":[38.8,-77.2],
  "WA-1":[47.8,-122.2],"WA-2":[48.5,-122.5],"WA-3":[46.5,-122.8],"WA-4":[47.0,-120.5],"WA-5":[47.5,-117.5],"WA-6":[47.8,-123.0],"WA-7":[47.6,-122.3],"WA-8":[47.4,-121.5],"WA-9":[47.3,-122.2],"WA-10":[47.2,-122.4],
  "WV-1":[39.5,-80.0],"WV-2":[38.5,-81.5],
  "WI-1":[42.7,-88.0],"WI-2":[43.1,-89.4],"WI-3":[44.5,-91.5],"WI-4":[43.0,-87.9],"WI-5":[43.1,-88.2],"WI-6":[43.8,-88.5],"WI-7":[45.5,-90.5],"WI-8":[44.8,-88.0],
  "WY-1":[42.9,-107.5]
};

export const ABBR_TO_NAME = {AL:"Alabama",AK:"Alaska",AZ:"Arizona",AR:"Arkansas",CA:"California",CO:"Colorado",CT:"Connecticut",DE:"Delaware",FL:"Florida",GA:"Georgia",HI:"Hawaii",ID:"Idaho",IL:"Illinois",IN:"Indiana",IA:"Iowa",KS:"Kansas",KY:"Kentucky",LA:"Louisiana",ME:"Maine",MD:"Maryland",MA:"Massachusetts",MI:"Michigan",MN:"Minnesota",MS:"Mississippi",MO:"Missouri",MT:"Montana",NE:"Nebraska",NV:"Nevada",NH:"New Hampshire",NJ:"New Jersey",NM:"New Mexico",NY:"New York",NC:"North Carolina",ND:"North Dakota",OH:"Ohio",OK:"Oklahoma",OR:"Oregon",PA:"Pennsylvania",RI:"Rhode Island",SC:"South Carolina",SD:"South Dakota",TN:"Tennessee",TX:"Texas",UT:"Utah",VT:"Vermont",VA:"Virginia",WA:"Washington",WV:"West Virginia",WI:"Wisconsin",WY:"Wyoming"};
export const NAME_TO_ABBR = Object.fromEntries(Object.entries(ABBR_TO_NAME).map(([a,n])=>[n,a]));

export const pastel = {green:"#8cc1a5",blue:"#a8bdd0",pink:"#cb90a2",yellow:"#e6d69b"};
export const DEFAULT_COLORS = {"Washington":pastel.green,"Oregon":pastel.blue,"California":pastel.pink,"Nevada":pastel.green,"Idaho":pastel.pink,"Montana":pastel.blue,"Wyoming":pastel.yellow,"Utah":pastel.blue,"Arizona":pastel.yellow,"New Mexico":pastel.pink,"Colorado":pastel.green,"North Dakota":pastel.pink,"South Dakota":pastel.green,"Nebraska":pastel.blue,"Kansas":pastel.pink,"Minnesota":pastel.yellow,"Iowa":pastel.pink,"Missouri":pastel.green,"Wisconsin":pastel.blue,"Illinois":pastel.yellow,"Michigan":pastel.green,"Indiana":pastel.pink,"Ohio":pastel.yellow,"Texas":pastel.green,"Oklahoma":pastel.yellow,"Arkansas":pastel.pink,"Louisiana":pastel.blue,"Mississippi":pastel.green,"Alabama":pastel.pink,"Georgia":pastel.green,"Florida":pastel.blue,"Tennessee":pastel.yellow,"Kentucky":pastel.blue,"Virginia":pastel.green,"West Virginia":pastel.pink,"North Carolina":pastel.blue,"South Carolina":pastel.pink,"Pennsylvania":pastel.green,"New York":pastel.pink,"New Jersey":pastel.yellow,"Delaware":pastel.yellow,"Maryland":pastel.blue,"Connecticut":pastel.green,"Rhode Island":pastel.blue,"Massachusetts":pastel.yellow,"Vermont":pastel.green,"New Hampshire":pastel.yellow,"Maine":pastel.blue,"Alaska":pastel.pink,"Hawaii":pastel.blue};

/** Map / list colors for modern major parties. */
export const PARTY_COLOR_REPUBLICAN = "#c0525a";
export const PARTY_COLOR_DEMOCRAT = "#5a7fa8";
export const PARTY_COLOR_UNKNOWN = "#888888";

/** Distinct fills for historical / third parties (stable “random” assignment). */
const OTHER_PARTY_PALETTE = [
  "#c47b2d", "#2a9d8f", "#6a4c93", "#e9c46a", "#264653",
  "#f4a261", "#8ab17d", "#9b5de5", "#00bbf9", "#fee440",
  "#f15bb5", "#00f5d4", "#b56576", "#6d6875", "#ff7b54",
  "#3d405b", "#81b29a", "#e07a5f", "#8338ec", "#fb5607",
  "#ff006e", "#06d6a0", "#118ab2", "#ffd166", "#073b4c",
  "#a3b18a", "#bc6c25", "#7f5539", "#4a4e69", "#9a8c98",
  "#c9ada7", "#22223b", "#4cc9f0", "#f72585", "#7209b7",
  "#4895ef", "#560bad", "#f77f00", "#fcbf49", "#eae2b7",
  "#003049", "#2b2d42", "#8d99ae", "#70e000", "#38b000",
  "#008000", "#b5179e", "#480ca8", "#3c096c", "#10002b",
  "#ff9f1c", "#2ec4b6",
];

/** Known non-D/R parties from RepsTerms — each gets a unique palette color. */
const OTHER_PARTY_NAMES = [
  "Adams",
  "Adams Republican",
  "Adams-Clay Federalist",
  "Adams-Clay Republican",
  "American",
  "American (Know-Nothing)",
  "American Laborite",
  "Anti-Administration",
  "Anti-Democrat",
  "Anti-Jacksonian",
  "Anti-Lecompton Democrat",
  "Anti-Masonic",
  "Conservative",
  "Conservative Republican",
  "Constitutional Unionist",
  "Crawford Federalist",
  "Crawford Republican",
  "Democratic Republican",
  "Farmer Laborite",
  "Federalist",
  "Free Soil",
  "Greenback",
  "Independence Party (Minnesota)",
  "Independent",
  "Independent Democrat",
  "Independent Republican",
  "Independent Whig",
  "Jackson Democrat",
  "Jackson Federalist",
  "Jackson Republican",
  "Jacksonian",
  "Labor",
  "Law and Order",
  "Liberal",
  "Liberal Republican",
  "Liberty",
  "Nullifier",
  "Opposition",
  "Populist",
  "Pro-Administration",
  "Progressive",
  "Progressive Republican",
  "Prohibitionist",
  "Readjuster",
  "Silver",
  "Silver Republican",
  "Socialist",
  "States Rights",
  "Unconditional Unionist",
  "Unionist",
  "Whig",
];

export function normalizePartyName(party) {
  return String(party || "")
    .trim()
    .replace(/\s+/g, " ")
    .toLowerCase();
}

function hashPartyName(key) {
  let h = 2166136261;
  for (let i = 0; i < key.length; i += 1) {
    h ^= key.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** Shuffle palette indices with a fixed seed so assignment looks random but stable. */
function seededOrder(length, seed) {
  const idx = Array.from({ length }, (_, i) => i);
  let s = seed >>> 0;
  for (let i = length - 1; i > 0; i -= 1) {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    const j = s % (i + 1);
    [idx[i], idx[j]] = [idx[j], idx[i]];
  }
  return idx;
}

const OTHER_PARTY_COLOR_BY_KEY = (() => {
  const map = Object.create(null);
  const order = seededOrder(OTHER_PARTY_PALETTE.length, 0xC0FFEE);
  OTHER_PARTY_NAMES.forEach((name, i) => {
    map[normalizePartyName(name)] =
      OTHER_PARTY_PALETTE[order[i % OTHER_PARTY_PALETTE.length]];
  });
  return map;
})();

export function partyColor(party) {
  const key = normalizePartyName(party);
  if (!key || key === "?" || key === "unknown") return PARTY_COLOR_UNKNOWN;
  if (key === "republican") return PARTY_COLOR_REPUBLICAN;
  if (key === "democrat") return PARTY_COLOR_DEMOCRAT;
  if (OTHER_PARTY_COLOR_BY_KEY[key]) return OTHER_PARTY_COLOR_BY_KEY[key];
  return OTHER_PARTY_PALETTE[hashPartyName(key) % OTHER_PARTY_PALETTE.length];
}

export const GENDER_COLOR_MALE = "#5a7fa8";
export const GENDER_COLOR_FEMALE = "#cb90a2";
export const GENDER_COLOR_UNKNOWN = "#9aa3ad";

export function genderColor(gender) {
  const key = String(gender || "").trim().toLowerCase();
  if (key === "m" || key === "male" || key === "man" || key === "men") return GENDER_COLOR_MALE;
  if (key === "f" || key === "female" || key === "woman" || key === "women") return GENDER_COLOR_FEMALE;
  return GENDER_COLOR_UNKNOWN;
}

export function normalizeGenderLabel(gender) {
  const key = String(gender || "").trim().toLowerCase();
  if (key === "m" || key === "male" || key === "man" || key === "men") return "Male";
  if (key === "f" || key === "female" || key === "woman" || key === "women") return "Female";
  return "";
}

export const STATIC_HOUSE = {CA:52,TX:38,FL:28,NY:26,PA:17,IL:17,OH:15,GA:14,NC:14,MI:13,NJ:12,VA:11,WA:10,AZ:9,MA:9,IN:9,TN:9,MO:8,MD:8,WI:8,MN:8,CO:8,SC:7,AL:7,LA:6,KY:6,OR:6,OK:5,CT:5,NV:4,AR:4,IA:4,MS:4,KS:4,UT:4,NM:3,NE:3,ID:2,HI:2,NH:2,ME:2,RI:2,MT:2,WV:2,SD:1,ND:1,AK:1,DE:1,VT:1,WY:1};
export const STATIC_SENATE = Object.fromEntries(Object.keys(ABBR_TO_NAME).map(a=>[a,2]));
export const BADGE_OFFSETS = { FL:[12,0], LA:[-12,0], MI:[12,14] };
