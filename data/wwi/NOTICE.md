# Wide World Importers sample data

The demo company is built from Microsoft's **Wide World Importers** sample database
(`WideWorldImporters-Standard.bacpac`, release `wide-world-importers-v1.0` of
https://github.com/microsoft/sql-server-samples).

- `source/` holds the purchasing tables decoded from that file by `tools/wwi_bacpac.py`, unchanged except that
  long free-text and binary columns (photos, comments, map points) are left out.
- `tools/build_wwi_data.py` turns them into the app's demo dataset (`data/*.csv`): WWI's own suppliers, US dollar
  amounts and 15% sales tax, with made-up EINs and bank routing numbers and dates moved to 2026. Every company in
  it is fictional.

The sample is published under the MIT licence:

```
Microsoft SQL Server Sample Code

Copyright (c) Microsoft Corporation

All rights reserved.

MIT License.

Permission is hereby granted, free of charge, to any person obtaining a copy
 of this software and associated documentation files (the "Software"), to deal
 in the Software without restriction, including without limitation the rights
 to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 copies of the Software, and to permit persons to whom the Software is
 furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
 all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
 THE SOFTWARE.
```
